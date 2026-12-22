from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Callable

from .archive import (
    ARCHIVE_INCOMPLETE_ERROR,
    ARCHIVE_NO_MODEL_FOLDERS_ERROR,
    ArchiveListingError,
    list_archive_entries,
)
from .civitai_client import CivitaiClient, CivitaiRequestError
from .fallback_http import FallbackHttp
from .file_roles import is_helper_file
from .path_identity import path_key
from .path_resolver import list_model_files, normalize_model_types, resolve_model_roots
from .preview_fallback import FallbackOutcome, PreviewFallback
from .rename_store import BASE_CODES_FILENAME
from .sidecar import (
    info_sidecar_path,
    preview_sidecar_path,
    read_json,
    sidecar_identifies_model,
    stored_sha256,
    write_json,
)
from .hashing import HashCache, HashingCancelled, sha256_file

ProgressCallback = Callable[[int, int, str], None]
ItemCallback = Callable[[dict], None]
FilesCallback = Callable[[list[dict]], None]

# What wrote an info file, in its ``extensions.source``.
_INFO_SOURCE = "comfy-civitai-updater"
# What the summary counts a result under, by its status.
_COUNT_OF_STATUS = {"ok": "resolved", "not_found": "notFound", "skipped": "skipped", "error": "errors"}


def client_from_settings(
    config: dict, *, should_stop=None, max_timeout: int | None = None, max_retries: int | None = None
) -> CivitaiClient:
    """A Civitai client from the settings, its patience capped where somebody waits for the answer."""
    timeout = int(config.get("requestTimeoutSeconds", 30))
    retries = int(config.get("maxRetries", 4))
    return CivitaiClient(
        api_key=config.get("apiKey", ""),
        timeout_seconds=timeout if max_timeout is None else min(timeout, max_timeout),
        max_retries=retries if max_retries is None else min(retries, max_retries),
        should_stop=should_stop,
    )


class UpdaterService:
    def __init__(self, config_store):
        self.config_store = config_store

    def run_scan(
        self,
        payload: dict,
        progress: ProgressCallback,
        item_callback: ItemCallback | None = None,
        control=None,
    ) -> tuple[dict, list[dict]]:
        return self._run(payload, progress, mode="scan", item_callback=item_callback, control=control)

    def run_check_updates(
        self,
        payload: dict,
        progress: ProgressCallback,
        item_callback: ItemCallback | None = None,
        control=None,
        files_callback: FilesCallback | None = None,
        client=None,
    ) -> tuple[dict, list[dict]]:
        return self._run(
            payload, progress, mode="check", item_callback=item_callback, control=control,
            files_callback=files_callback, client=client,
        )

    def make_client(self, should_stop=None) -> CivitaiClient:
        """A Civitai client from the settings, for a caller that shares one across passes."""
        return client_from_settings(self.config_store.get(), should_stop=should_stop)

    def get_effective_roots(
        self, model_types: list[str] | None = None, include_custom_paths: bool = True
    ) -> dict[str, list[str]]:
        config = self.config_store.get()
        normalized = normalize_model_types(model_types)
        roots = resolve_model_roots(config, normalized, include_custom_paths=include_custom_paths)
        return {model_type: [str(path) for path in paths] for model_type, paths in roots.items()}

    def inspect_current_files(self) -> tuple[set[str], list[dict]]:
        """Return current model paths and non-fatal sidecar discovery warnings."""
        config = self.config_store.get()
        model_types = normalize_model_types(None)
        roots = resolve_model_roots(config, model_types, include_custom_paths=True)
        sidecar_warnings: list[dict] = []
        files = list_model_files(
            roots,
            include_sidecar_only=bool(config.get("treatSidecarsAsInstalled", True)),
            sidecar_warnings=sidecar_warnings,
        )
        return {path_key(str(f["path"])) for f in files}, sidecar_warnings

    def _run(
        self,
        payload: dict,
        progress: ProgressCallback,
        mode: str,
        item_callback: ItemCallback | None = None,
        control=None,
        files_callback: FilesCallback | None = None,
        client=None,
    ) -> tuple[dict, list[dict]]:
        hashes = HashCache(self.config_store.data_dir)
        try:
            return self._run_files(
                payload, progress, mode, hashes, item_callback=item_callback, control=control,
                files_callback=files_callback, client=client,
            )
        finally:
            hashes.save()

    def _run_files(
        self,
        payload: dict,
        progress: ProgressCallback,
        mode: str,
        hashes: HashCache,
        item_callback: ItemCallback | None = None,
        control=None,
        files_callback: FilesCallback | None = None,
        client=None,
    ) -> tuple[dict, list[dict]]:
        config = self.config_store.get()
        model_types = normalize_model_types(payload.get("modelTypes"))
        include_custom = bool(payload.get("includeCustomPaths", True))
        refetch_metadata = bool(payload.get("refetchMetadata", False))
        force_rehash = bool(payload.get("forceRehash", False))
        request_delay_seconds = max(0.0, int(config.get("requestDelayMs", 120)) / 1000.0)

        roots = resolve_model_roots(config, model_types, include_custom_paths=include_custom)
        sidecar_warnings: list[dict] = []
        files = _dedupe_model_files(
            list_model_files(
                roots,
                include_sidecar_only=bool(config.get("treatSidecarsAsInstalled", True)),
                sidecar_warnings=sidecar_warnings,
            )
        )
        hashes.prune(
            [root for type_roots in roots.values() for root in type_roots], [entry["path"] for entry in files]
        )
        total = len(files)
        counts: Counter = Counter()
        items: list[dict] = []
        if files_callback:
            files_callback(files)

        progress(0, total, f"Discovered {total} model files")

        should_stop = control.is_cancelled if control else None
        if client is None:
            client = self.make_client(should_stop)
        # Files still without a preview after the Civitai step ask the other sources.
        fallback = (
            _ScanFallback(config, self.config_store.data_dir, should_stop)
            if mode == "scan" and PreviewFallback.is_enabled(config)
            else None
        )

        for index, model_entry in enumerate(files, start=1):
            if _stopped_after_pause(control):
                break

            model_path = model_entry["path"]
            model_type = model_entry["modelType"]
            info_path = model_entry.get("infoPath")
            preview_path = model_entry.get("previewPath")
            metadata_only = bool(model_entry.get("metadataOnly"))
            progress(index - 1, total, f"{mode}: {model_path.name}")
            sent = _requests_sent(client, fallback)

            try:
                item = self._process_one(
                    client=client,
                    model_path=model_path,
                    model_type=model_type,
                    mode=mode,
                    refetch_metadata=refetch_metadata,
                    force_rehash=force_rehash,
                    info_path=info_path,
                    preview_path=preview_path,
                    metadata_only=metadata_only,
                    should_stop=should_stop,
                    hashes=hashes,
                )
            except HashingCancelled:
                break
            except Exception as exc:  # noqa: BLE001 - return per-file errors without killing the whole job
                item = _error_item(model_path, model_type, metadata_only, exc)
            # A lookup cut short by Stop can look like "not found"; the job is
            # over anyway, so it is not reported.
            if _stopped(control):
                break
            # modelPath is the sidecar for a metadata-only entry, so the card
            # copies this path to the weights instead.
            item["filePath"] = str(model_entry.get("filePath") or model_path)

            preview = preview_path or preview_sidecar_path(model_path)
            # Not for a file that errored: Civitai may serve it next time, and a
            # preview from elsewhere would then keep out Civitai's own.
            if (
                fallback is not None
                and not metadata_only
                and item.get("status") != "error"
                and not preview.exists()
            ):
                # Pause and Stop hold here as they do before the Civitai step.
                if _stopped_after_pause(control):
                    break
                outcome = fallback.run(
                    model_path=model_path,
                    info_path=info_path or info_sidecar_path(model_path),
                    preview_path=preview,
                    local_hash=item.get("localHash") or "",
                    refetch=refetch_metadata,
                    on_source=_announce_source(progress, index - 1, total, model_path.name),
                )
                # As above: a lookup cut short by Stop is not reported.
                if _stopped(control):
                    break
                if outcome is not None:
                    item["fallbackSource"] = outcome.source
                    counts["previewsFound"] += int(outcome.preview_written)
            item.setdefault("fallbackSource", "")
            item["hasLocalPreview"] = preview.exists()

            _count(counts, item)
            items.append(item)
            if item_callback:
                item_callback(item)
            progress(index, total, f"Processed {index}/{total}")
            if (
                request_delay_seconds > 0
                and item.get("status") != "skipped"
                and _requests_sent(client, fallback) != sent
            ):
                time.sleep(request_delay_seconds)

        summary = {
            "mode": mode,
            "total": total,
            "notFound": counts["notFound"],
            "errors": counts["errors"],
            "modelTypes": model_types,
            "includeCustomPaths": include_custom,
            "sidecarWarnings": sidecar_warnings,
        }
        if mode == "scan":
            summary.update(
                refreshed=counts["resolved"], skipped=counts["skipped"], previewsFound=counts["previewsFound"]
            )
        else:
            summary.update(resolved=counts["resolved"], withUpdates=counts["withUpdates"])
        return summary, items

    def check_one(self, client: CivitaiClient, model_path: Path, model_type: str) -> dict:
        """One file's check result, as Check for Updates would give it now: for a card after a change."""
        item = self._process_one(
            client=client,
            model_path=model_path,
            model_type=model_type,
            mode="check",
            refetch_metadata=False,
            force_rehash=False,
        )
        item["filePath"] = str(model_path)
        return item

    def _process_one(
        self,
        client: CivitaiClient,
        model_path: Path,
        model_type: str,
        mode: str,
        refetch_metadata: bool,
        force_rehash: bool,
        info_path: Path | None = None,
        preview_path: Path | None = None,
        metadata_only: bool = False,
        should_stop=None,
        read_only: bool = False,
        existing_info: dict | None = None,
        hashes: HashCache | None = None,
    ) -> dict:
        # existing_info is the info file as already read (the archive's
        # listing), so a drive lost since does not turn the model unknown.
        info_path = info_path or info_sidecar_path(model_path)
        info = read_json(info_path) if existing_info is None else existing_info
        file = _ModelFile(
            path=model_path,
            model_type=model_type,
            metadata_only=metadata_only,
            info_path=info_path,
            preview_path=preview_path or preview_sidecar_path(model_path),
            read_only=read_only,
            info=info,
            has_identity=_sidecar_identifies_model(info),
            stored_hash=_stored_sha256(info),
        )
        if mode == "scan" and file.has_identity and not refetch_metadata:
            return _skipped_item(client, file)

        def hash_now() -> str:
            # A stub sidecar already holds the file's hash: reuse it so a model
            # Civitai did not know last time is retried with one API call
            # instead of re-hashing gigabytes. Force rehash bypasses this.
            if file.stored_hash and not force_rehash:
                return file.stored_hash

            def read_file() -> str:
                return sha256_file(model_path, should_stop=should_stop)

            return hashes.sha256(model_path, read_file, fresh=force_rehash) if hashes else read_file()

        local_hash, version_data, model_id = _identify(client, file, hash_now, mode=mode, force_rehash=force_rehash)
        if not version_data or not model_id:
            return _not_found_item(file, local_hash, mode=mode)
        if mode == "scan":
            return _refreshed_item(client, file, version_data, model_id, local_hash)
        return _checked_item(client, file, version_data, model_id, local_hash)

    def run_archive_check(
        self,
        payload: dict,
        progress: ProgressCallback,
        item_callback: ItemCallback | None = None,
        control=None,
        *,
        archive_root: Path,
        client=None,
    ) -> tuple[dict, list[dict]]:
        """Check the models in the archive folder against Civitai without writing there."""
        config = self.config_store.get()
        model_types = normalize_model_types(payload.get("modelTypes"))
        include_custom = bool(payload.get("includeCustomPaths", True))
        request_delay_seconds = max(0.0, int(config.get("requestDelayMs", 120)) / 1000.0)

        type_roots = resolve_model_roots(config, model_types, include_custom_paths=include_custom)
        try:
            entries, counts = list_archive_entries(archive_root, type_roots)
        except ArchiveListingError:
            # A partial listing would drop archived rows: the last results stay.
            return {"mode": "archive", "archiveError": ARCHIVE_INCOMPLETE_ERROR}, []
        if not counts["typeFolders"]:
            # Not laid out like the models folder (or an empty, unmounted mount
            # point): reporting every archived model gone would be wrong.
            return {"mode": "archive", "archiveError": ARCHIVE_NO_MODEL_FOLDERS_ERROR}, []
        entries = [entry for entry in entries if entry["modelType"] in model_types]
        total = len(entries)
        progress(0, total, f"Discovered {total} archived models")

        should_stop = control.is_cancelled if control else None
        if client is None:
            client = self.make_client(should_stop)
        results: Counter = Counter()
        items: list[dict] = []

        for index, entry in enumerate(entries, start=1):
            if _stopped_after_pause(control):
                break

            info_path = entry["infoPath"]
            progress(index - 1, total, f"archive: {info_path.name}")
            sent = _requests_sent(client)
            try:
                item = self._process_one(
                    client=client,
                    model_path=entry["path"],
                    model_type=entry["modelType"],
                    mode="check",
                    refetch_metadata=False,
                    force_rehash=False,
                    info_path=info_path,
                    preview_path=entry["previewPath"],
                    metadata_only=True,
                    should_stop=should_stop,
                    read_only=True,
                    existing_info=entry["info"],
                )
            except HashingCancelled:
                break
            except Exception as exc:  # noqa: BLE001 - return per-file errors without killing the whole job
                info = entry["info"]
                model_id = str(info.get("modelId") or "") if isinstance(info, dict) else ""
                item = _error_item(entry["path"], entry["modelType"], True, exc, model_id=model_id)
            # A lookup cut short by Stop can look like "not found"; not reported.
            if _stopped(control):
                break
            item["archived"] = True
            item["filePath"] = str(entry["filePath"])

            _count(results, item)
            items.append(item)
            if item_callback:
                item_callback(item)
            progress(index, total, f"Processed {index}/{total}")
            if request_delay_seconds > 0 and _requests_sent(client) != sent:
                time.sleep(request_delay_seconds)

        summary = {
            "mode": "archive",
            "total": total,
            "resolved": results["resolved"],
            "withUpdates": results["withUpdates"],
            "notFound": results["notFound"],
            "errors": results["errors"],
            "withoutInfo": counts["withoutInfo"],
        }
        return summary, items


def _stopped(control) -> bool:
    return control is not None and control.is_cancelled()


def _stopped_after_pause(control) -> bool:
    """Wait while the job is paused; then whether it was stopped."""
    if control is not None:
        control.wait_if_paused()
    return _stopped(control)


def _count(counts: Counter, item: dict) -> None:
    counts[_COUNT_OF_STATUS[item["status"]]] += 1
    if item["hasUpdate"]:
        counts["withUpdates"] += 1


def _requests_sent(*askers) -> tuple:
    """How many requests each client has sent; the same again when nothing was asked in between."""
    return tuple(getattr(asker, "request_count", 0) for asker in askers)


def _dedupe_model_files(files: list[dict]) -> list[dict]:
    seen = set()
    deduped = []
    for entry in files:
        path = path_key(str(entry["path"]))
        if path in seen:
            continue
        seen.add(path)
        deduped.append(entry)
    return deduped


# --- looking one file up -----------------------------------------------------------


@dataclass(frozen=True)
class _ModelFile:
    """A file to look up, with what its info file says of it."""

    path: Path
    model_type: str
    metadata_only: bool
    info_path: Path
    preview_path: Path
    # For the archive: nothing next to its files may be written, so no info
    # file rewrite and no preview download.
    read_only: bool
    info: dict | None
    # The info file identifies a model only when it carries both ids. The stub
    # written for a not_found file records the hash but no identity, so it
    # must not count as "metadata already fetched".
    has_identity: bool
    stored_hash: str


def _identify(
    client: CivitaiClient, file: _ModelFile, hash_now: Callable[[], str], *, mode: str, force_rehash: bool
) -> tuple[str | None, dict | None, int | str | None]:
    """Which version the file is: its hash (None when nothing asked for it), the version's data, its model's id."""

    def by_hash(file_hash: str | None = None) -> tuple[str, dict | None, int | str | None]:
        file_hash = file_hash or hash_now()
        # Only Civitai saying it has no such hash is "not found"; a refused
        # key, rate limit or outage raises and is reported as an error.
        found = _unless_missing(client.get_version_by_hash, file_hash)
        return file_hash, found, found.get("modelId") if found else None

    if file.has_identity and (file.metadata_only or not force_rehash):
        if mode == "check":
            version_data = _version_in(file.info)
            if not file.read_only:
                _download_preview_if_needed(client, file.preview_path, version_data)
            return None, version_data, version_data["modelId"]
        # A scan that refetches. A transient failure raises: re-hashing gigabytes cannot help then.
        version_data = _unless_missing(client.get_version, file.info.get("id"))
        if version_data:
            return None, version_data, version_data.get("modelId") or file.info.get("modelId")
        # Civitai no longer has the sidecar's version id.
        return (None, None, None) if file.metadata_only else by_hash()
    if file.metadata_only:
        return None, None, None

    # Civitai's hash lookup names one listing per file, the first
    # upload, which can be a repost. So while the file is the one
    # its info file records, the listing there stays (found for
    # this file, or chosen by the user), and a source chosen off
    # Civitai is not asked about at all. Force rehash only finds
    # out whether the file changed.
    if not file.stored_hash or not (file.has_identity or _linked_record(file.info)):
        return by_hash()
    file_hash = hash_now()
    if file_hash != file.stored_hash:
        return by_hash(file_hash)
    if not file.has_identity:
        return file_hash, None, None  # chosen elsewhere: the info file says what it is
    version_data = _unless_missing(client.get_version, file.info.get("id"))
    if not version_data:
        return by_hash(file_hash)
    return file_hash, version_data, version_data.get("modelId")


def _version_in(info: dict) -> dict:
    """The version an info file holds, as Civitai's API gives one."""
    return {
        "id": info.get("id"),
        "name": info.get("name"),
        "baseModel": info.get("baseModel", ""),
        "modelId": info.get("modelId"),
        "downloadUrl": info.get("downloadUrl"),
        "publishedAt": info.get("publishedAt", ""),
        "createdAt": info.get("createdAt", ""),
        "model": info.get("model", {}),
        "images": info.get("images", []),
    }


def _skipped_item(client: CivitaiClient, file: _ModelFile) -> dict:
    """A scan's result for a file whose info file already identifies it."""
    if not file.read_only:
        _download_preview_if_needed(client, file.preview_path, file.info)
    return _version_item(
        file, "skipped", file.info,
        modelId=file.info.get("modelId", ""),
        nsfw=bool(file.info.get("nsfw")) or _model_nsfw(file.info),
    )


def _not_found_item(file: _ModelFile, local_hash: str | None, *, mode: str) -> dict:
    """The result of a file Civitai has no version for. A scan notes the miss in its info file."""
    item = _listing_item(file, "not_found", localHash=local_hash or "")
    # What another source found still describes this file unless it was replaced since.
    filled_elsewhere = bool(_fallback_record(file.info))
    replaced = _replaced(file.stored_hash, local_hash)
    if filled_elsewhere and not replaced:
        item.update(_fallback_fields(file.info, file.path.name))
    # A failed lookup cannot tell "removed" from "Civitai is down", so
    # it never replaces a sidecar that already identifies the model.
    # What another source found is kept until the file is replaced,
    # ids or not: it described the old file.
    rewrite = replaced if filled_elsewhere else not file.has_identity
    if mode == "scan" and not file.metadata_only and rewrite and not file.read_only:
        write_json(
            file.info_path,
            {
                "id": "",
                "modelId": "",
                "name": file.path.name,
                "files": [{"hashes": {"SHA256": local_hash or ""}}],
                "extensions": {"source": _INFO_SOURCE},
            },
        )
    return item


def _refreshed_item(
    client: CivitaiClient, file: _ModelFile, version_data: dict, model_id: int | str, local_hash: str | None
) -> dict:
    """A scan's result for a file Civitai knows; its info file and preview are written."""
    same_version = str(version_data.get("id") or "") == str((file.info or {}).get("id") or "")
    # A refetch of the same version keeps the hash the info file had.
    info = _info_payload(version_data, local_hash or (file.stored_hash if same_version else ""))
    linked = _linked_record(file.info)
    if linked and same_version:
        info["extensions"]["linked"] = linked
    if not file.read_only:
        write_json(file.info_path, info)
        _download_preview_if_needed(client, file.preview_path, version_data)
    return _version_item(
        file, "ok", version_data,
        modelId=str(model_id),
        localHash=local_hash or "",
        localVersionId=version_data.get("id"),
        modelUrl=client.model_page_url(model_id),
        versionUrl=client.version_page_url(model_id, version_data.get("id")),
        nsfw=_model_nsfw(version_data),
    )


def _checked_item(
    client: CivitaiClient, file: _ModelFile, version_data: dict, model_id: int | str, local_hash: str | None
) -> dict:
    """A check's result: the file's version beside its model's releases on Civitai."""
    try:
        creator_name, model_versions, is_nsfw = client.get_model_versions_for_model(model_id)
    except CivitaiRequestError as exc:
        return _failed_check_item(client, file, version_data, model_id, local_hash, exc)
    remote_versions = _normalize_remote_versions(client, model_id, model_versions)
    local_id = str(version_data.get("id") or "")
    local_date = _version_date(version_data)
    local_remote = next((entry for entry in remote_versions if entry["versionId"] == local_id), {})
    # Sidecars written by other tools may carry no release date. Without
    # one, nothing can be judged newer, so take the date Civitai reports
    # for the very same version.
    if not local_date and local_remote:
        local_date = local_remote["versionDate"]
        version_data = {**version_data, "publishedAt": local_date}
    # A VAE or an encoder's LoRA on a checkpoint's page: the page's releases are the
    # checkpoint's, so none of them is a newer version of this file.
    helper = is_helper_file(
        file.model_type,
        _listing_type(version_data),
        _files_of(model_versions, local_id),
        local_hash or file.stored_hash,
    )
    if helper:
        remote_versions = []
    newer = [
        entry
        for entry in remote_versions
        if local_date and entry["versionId"] != local_id and entry["versionDate"] > local_date
    ]
    newest = newer[0] if newer else {}

    local_preview_url, local_preview_type = _first_preview(version_data)
    # Sidecars written while the API was SFW-filtered often carry empty
    # image lists. Backfill the local preview from the freshly fetched
    # remote data for the same version so those models heal on re-check.
    if not local_preview_url and local_remote.get("previewUrl"):
        local_preview_url, local_preview_type = local_remote["previewUrl"], local_remote["previewType"]
        if not file.read_only and not file.preview_path.exists():
            _download_preview_media(client, file.preview_path, local_preview_url, local_preview_type)
    # Pick url and type as a pair so a local video preview keeps its
    # "video" type instead of inheriting the empty remote entry's default.
    if newest.get("previewUrl"):
        preview_url, preview_type = newest["previewUrl"], newest["previewType"]
    else:
        preview_url, preview_type = local_preview_url, local_preview_type

    if local_hash and not file.read_only:
        try:
            write_json(file.info_path, _info_payload(version_data, local_hash))
        except OSError as exc:
            # The sidecar only caches this lookup; a read-only folder must
            # not turn a found update into an error.
            print(f"Civitai updater: could not write {file.info_path} ({exc})")
        _download_preview_if_needed(client, file.preview_path, version_data)

    item = _version_item(
        file, "ok", version_data,
        modelId=str(model_id),
        localHash=local_hash or "",
        localVersionId=local_id,
        localVersionDate=local_date,
        latestVersionId=newest.get("versionId", ""),
        latestVersionName=newest.get("versionName", ""),
        latestBaseModel=newest.get("baseModel", ""),
        latestVersionDate=newest.get("versionDate", ""),
        hasUpdate=bool(newest),
        creatorName=creator_name,
        previewUrl=preview_url,
        previewType=preview_type,
        localPreviewUrl=local_preview_url,
        localPreviewType=local_preview_type,
        remoteVersions=remote_versions,
        modelUrl=client.model_page_url(model_id),
        versionUrl=newest.get("versionUrl", "") or client.version_page_url(model_id, local_id),
        downloadUrl=newest.get("downloadUrl", ""),
        nsfw=is_nsfw,
    )
    if helper:
        item["helperFile"] = True
    model_stats = client.model_stats(model_id)
    if model_stats:
        item["modelStats"] = model_stats
    return item


def _failed_check_item(
    client: CivitaiClient,
    file: _ModelFile,
    version_data: dict,
    model_id: int | str,
    local_hash: str | None,
    exc: CivitaiRequestError,
) -> dict:
    """A check's result when the model's releases could not be fetched: what is known without them."""
    preview_url, preview_type = _first_preview(version_data)
    # A removed model's creator and source can only come from its info file.
    info_applies = not _replaced(file.stored_hash, local_hash)
    creator_name = _creator_name(file.info) if info_applies else ""
    return _version_item(
        file, "error", version_data,
        error=str(exc),
        modelId=str(model_id),
        localHash=local_hash or "",
        localVersionDate=_version_date(version_data),
        creatorName=creator_name,
        creatorStatus=_creator_status(client, creator_name) if exc.status == 404 else "",
        fallbackSource=_fallback_source(file.info) if info_applies else "",
        localPreviewUrl=preview_url,
        localPreviewType=preview_type,
        modelUrl=client.model_page_url(model_id),
        versionUrl=client.version_page_url(model_id, version_data.get("id")),
    )


def _item(model_path: Path, model_type: str, metadata_only: bool, status: str, **fields) -> dict:
    """One file's result: what every result has, with ``fields`` over it."""
    return {
        "modelPath": str(model_path),
        "modelType": model_type,
        "metadataOnly": metadata_only,
        "modelId": "",
        "status": status,
        "hasUpdate": False,
        "previewUrl": "",
        "previewType": "image",
        "nsfw": False,
        "lastCheckedAt": _utc_now(),
        **fields,
    }


def _error_item(
    model_path: Path, model_type: str, metadata_only: bool, exc: Exception, *, model_id: str = ""
) -> dict:
    """The result of a file whose look-up failed."""
    return _item(model_path, model_type, metadata_only, "error", modelId=model_id, error=str(exc))


def _listing_item(file: _ModelFile, status: str, **fields) -> dict:
    """A looked-up file's result; what ``fields`` leaves out of its listing is empty."""
    listing = {
        "modelName": "",
        "baseModel": "",
        "localHash": "",
        "remoteVersions": [],
        "modelUrl": "",
        "versionUrl": "",
        "downloadUrl": "",
    }
    return _item(file.path, file.model_type, file.metadata_only, status, **{**listing, **fields})


def _version_item(file: _ModelFile, status: str, version_data: dict, **fields) -> dict:
    """The result of a file whose version is known, without a later release unless ``fields`` has one."""
    preview_url, preview_type = _first_preview(version_data)
    version = {
        "modelName": _model_name(version_data),
        "baseModel": version_data.get("baseModel", ""),
        "localVersionId": version_data.get("id", ""),
        "localVersionName": version_data.get("name", ""),
        "latestVersionId": "",
        "latestVersionName": "",
        "latestBaseModel": "",
        "latestVersionDate": "",
        "previewUrl": preview_url,
        "previewType": preview_type,
    }
    return _listing_item(file, status, **{**version, **fields})


def _info_payload(version_data: dict, sha256_hash: str) -> dict:
    """What the info file gets: the version as Civitai has it, first of its files the one with this hash."""
    payload = dict(version_data)
    if sha256_hash:
        _file_first(payload, sha256_hash)
        _set_sha256_hash(payload, sha256_hash)
    payload["extensions"] = {
        **(payload.get("extensions") or {}), "source": _INFO_SOURCE, "updatedAt": _utc_now()
    }
    return payload


def sidecar_seed_item(model_entry: dict) -> dict | None:
    """Build a placeholder check result from a file's .civitai.info alone.

    It carries only the installed version (no remote versions), which is
    enough for grouping to stop offering that release as new while the file
    waits to be re-checked. Returns None when the sidecar cannot identify the
    version.
    """
    info = read_json(model_entry["infoPath"])
    if not isinstance(info, dict) or not info.get("modelId") or not info.get("id"):
        return None
    preview_url, preview_type = _first_preview(info)
    return {
        "modelPath": str(model_entry["path"]),
        "filePath": str(model_entry.get("filePath") or model_entry["path"]),
        "modelType": model_entry.get("modelType", ""),
        "metadataOnly": bool(model_entry.get("metadataOnly")),
        "modelId": str(info.get("modelId")),
        "modelName": _model_name(info),
        "baseModel": info.get("baseModel", ""),
        "status": "ok",
        "hasUpdate": False,
        "localVersionId": str(info.get("id")),
        "localVersionName": info.get("name", ""),
        "localVersionDate": _version_date(info),
        "previewUrl": preview_url,
        "previewType": preview_type,
        "localPreviewUrl": preview_url,
        "localPreviewType": preview_type,
        "remoteVersions": [],
        "nsfw": bool(info.get("nsfw")) or _model_nsfw(info),
    }


def _version_date(version_data: dict) -> str:
    for key in ("publishedAt", "createdAt"):
        value = version_data.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _model_name(version_data: dict) -> str:
    model = version_data.get("model")
    if isinstance(model, dict):
        name = model.get("name")
        if isinstance(name, str) and name:
            return name
    return ""


def _model_nsfw(version_data: dict) -> bool:
    model = version_data.get("model")
    return isinstance(model, dict) and bool(model.get("nsfw"))


def _listing_type(version_data: dict) -> str:
    model = version_data.get("model")
    return _text(model.get("type")) if isinstance(model, dict) else ""


def _files_of(model_versions: list[dict] | None, version_id: str) -> list:
    """What Civitai lists now for one version of a model."""
    for version in model_versions or []:
        if isinstance(version, dict) and str(version.get("id") or "") == version_id:
            files = version.get("files")
            return files if isinstance(files, list) else []
    return []


def _first_download_url(version_data: dict) -> str | None:
    direct_url = version_data.get("downloadUrl")
    if isinstance(direct_url, str) and direct_url:
        return direct_url

    files = version_data.get("files") or []
    for file_info in files:
        url = file_info.get("downloadUrl")
        if isinstance(url, str) and url:
            return url
    return None


def _first_preview(version_data: dict) -> tuple[str, str]:
    """Return (url, media_type) preferring images, falling back to video."""
    images = version_data.get("images") or []
    for preferred in ("image", "video"):
        for entry in images:
            if not isinstance(entry, dict) or entry.get("type") != preferred:
                continue
            url = entry.get("url")
            if isinstance(url, str) and url:
                return url, preferred
    return "", "image"


def _normalize_remote_versions(
    client: CivitaiClient,
    model_id: int | str,
    model_versions: list[dict] | None,
) -> list[dict]:
    normalized = []
    for version_data in model_versions or []:
        version_id = str(version_data.get("id") or "")
        version_date = _version_date(version_data)
        if not version_id or not version_date:
            continue
        preview_url, preview_type = _first_preview(version_data)
        normalized.append(
            {
                "versionId": version_id,
                "versionName": version_data.get("name", ""),
                "versionDate": version_date,
                "baseModel": version_data.get("baseModel", ""),
                "previewUrl": preview_url,
                "previewType": preview_type,
                "versionUrl": client.version_page_url(model_id, version_id),
                "downloadUrl": _first_download_url(version_data) or "",
                "availability": _version_availability(version_data),
                **_paid_access(version_data),
            }
        )
    normalized.sort(
        key=lambda version: (version.get("versionDate", ""), version.get("versionName", "").lower()),
        reverse=True,
    )
    return normalized


def _paid_access(version_data: dict) -> dict:
    """Whether downloading a release costs Buzz, and until when.

    ``paid`` is "permanent" (no free date), "early" (early access: free from
    ``paidUntil``, which can be empty when Civitai gives no end), or "".
    Civitai's public API names no price.
    """
    access = version_data.get("paidAccess")
    if isinstance(access, dict):
        if access.get("permanent"):
            return {"paid": "permanent", "paidUntil": ""}
        ends_at = access.get("endsAt") or version_data.get("earlyAccessDeadline")
        return {"paid": "early", "paidUntil": ends_at if isinstance(ends_at, str) else ""}
    # Releases fetched before paidAccess existed flag early access this way.
    if version_data.get("availability") == "EarlyAccess":
        deadline = version_data.get("earlyAccessDeadline")
        return {"paid": "early", "paidUntil": deadline if isinstance(deadline, str) else ""}
    return {"paid": "", "paidUntil": ""}


def _version_availability(version_data: dict) -> str:
    availability = version_data.get("availability")
    return availability if isinstance(availability, str) else ""


# Moved to sidecar.py; the old names stay importable from here.
_sidecar_identifies_model = sidecar_identifies_model
_stored_sha256 = stored_sha256


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _unless_missing(lookup, value) -> dict | None:
    """``lookup(value)`` strictly: None only when Civitai has no such item (400/404).

    Any other failure raises ``CivitaiRequestError``, which the job loop turns
    into an error item for the file.
    """
    try:
        return lookup(value, raise_on_error=True)
    except CivitaiRequestError as exc:
        if exc.status in (400, 404):
            return None
        raise


def _replaced(stored_hash: str, local_hash: str | None) -> bool:
    """True when the hash just computed differs from the one the info file records."""
    return bool(stored_hash and local_hash and local_hash.strip().lower() != stored_hash)


def _fallback_record(info: dict | None) -> dict:
    """The info file's ``extensions.fallback`` (which other source filled it in), or {}."""
    extensions = info.get("extensions") if isinstance(info, dict) else None
    record = extensions.get("fallback") if isinstance(extensions, dict) else None
    return record if isinstance(record, dict) else {}


def _fallback_source(info: dict | None) -> str:
    return _text(_fallback_record(info).get("source"))


def _creator_name(info: dict | None) -> str:
    creator = info.get("creator") if isinstance(info, dict) else None
    return _text(creator.get("username")) if isinstance(creator, dict) else ""


def _creator_status(client: CivitaiClient, username: str) -> str:
    """For a removed model: "active" if its creator still has models, "gone" if the account lists none,
    "missing" if Civitai has no such account, "" if unknown.

    One request per username per run; an unknown answer is remembered too.
    """
    if not username:
        return ""
    cache = client.creator_status_cache
    if username not in cache:
        cache[username] = client.creator_lookup(username) or ""
    return cache[username]


def _fallback_fields(info: dict, file_name: str) -> dict:
    """A No match card's fields from an info file another source filled in."""
    version_name = _text(info.get("name"))
    preview_url, preview_type = _first_preview(info)
    return {
        "modelName": _model_name(info),
        "creatorName": _creator_name(info),
        "baseModel": _text(info.get("baseModel")),
        # The stub's placeholder name is the file's own name, not a version.
        "localVersionName": "" if version_name == file_name else version_name,
        "nsfw": _model_nsfw(info),
        "fallbackSource": _fallback_source(info),
        "localPreviewUrl": preview_url,
        "localPreviewType": preview_type,
    }


# The progress line while each fallback source is asked about a file.
_FALLBACK_PROGRESS = {
    "ai-toolkit": "Looking in your ai-toolkit samples",
    "huggingface": "Asking Hugging Face for a preview",
    "civarchive": "Asking civarchive for a preview",
}


def _announce_source(progress: ProgressCallback, current: int, total: int, file_name: str) -> Callable[[str], None]:
    def announce(source: str) -> None:
        what = _FALLBACK_PROGRESS.get(source, "Looking for a preview elsewhere")
        progress(current, total, f"{what}: {file_name}")

    return announce


def _read_base_codes(data_dir: Path) -> dict[str, str]:
    """The renamer's base-model codes (name -> code), read only: its store rewrites the file when built.

    A missing or unreadable file gives {}.
    """
    payload = read_json(Path(data_dir) / BASE_CODES_FILENAME)
    codes = payload.get("codes") if isinstance(payload, dict) else None
    if not isinstance(codes, dict):
        return {}
    return {name: code for name, code in codes.items() if isinstance(name, str) and isinstance(code, str) and code}


class _ScanFallback:
    """One scan's preview fallback, built when the first file needs it.

    A failure is logged and costs only that file its fallback; the scan goes on.
    """

    def __init__(self, config: dict, data_dir: Path, should_stop=None) -> None:
        self._config = config
        self._data_dir = Path(data_dir)
        self._should_stop = should_stop
        self._http: FallbackHttp | None = None
        self._fallback: PreviewFallback | None = None

    @property
    def request_count(self) -> int:
        return self._http.request_count if self._http is not None else 0

    def run(
        self,
        *,
        model_path: Path,
        info_path: Path,
        preview_path: Path,
        local_hash: str,
        refetch: bool,
        on_source: Callable[[str], None],
    ) -> FallbackOutcome | None:
        try:
            if self._fallback is None:
                self._http = FallbackHttp(
                    timeout_seconds=int(self._config.get("requestTimeoutSeconds", 30)),
                    should_stop=self._should_stop,
                )
                base_codes = _read_base_codes(self._data_dir)
                self._fallback = PreviewFallback(self._config, self._data_dir, self._http, base_codes)
            return self._fallback.run(
                model_path=model_path,
                info_path=info_path,
                preview_path=preview_path,
                sha256=local_hash or stored_sha256(read_json(info_path)),
                refetch=refetch,
                on_source=on_source,
            )
        except Exception as exc:  # noqa: BLE001 - a fallback failure must not end the scan
            print(f"Civitai updater: could not look for a preview elsewhere for {model_path.name} ({exc})")
            return None


def _linked_record(info: dict | None) -> dict:
    """The info file's ``extensions.linked``: the source the user chose for this file, or {}."""
    extensions = info.get("extensions") if isinstance(info, dict) else None
    record = extensions.get("linked") if isinstance(extensions, dict) else None
    return record if isinstance(record, dict) else {}


def _file_first(version_data: dict, sha256_hash: str) -> None:
    """Move the version's file with this hash to the front: the info file's first file is the one it describes."""
    files = version_data.get("files")
    if not isinstance(files, list):
        return
    wanted = sha256_hash.strip().lower()

    def matches(entry) -> bool:
        hashes = entry.get("hashes") if isinstance(entry, dict) else None
        value = hashes.get("SHA256") if isinstance(hashes, dict) else ""
        return isinstance(value, str) and value.strip().lower() == wanted

    mine = [entry for entry in files if matches(entry)]
    if mine:
        version_data["files"] = mine + [entry for entry in files if not matches(entry)]


def _set_sha256_hash(version_data: dict, sha256_hash: str) -> None:
    files = version_data.get("files")
    if not isinstance(files, list) or not files:
        return
    first_file = files[0]
    if not isinstance(first_file, dict):
        return
    hashes = first_file.get("hashes")
    if not isinstance(hashes, dict):
        hashes = {}
    hashes["SHA256"] = sha256_hash
    first_file["hashes"] = hashes


def _download_preview_if_needed(
    client: CivitaiClient,
    preview_path: Path,
    version_data: dict,
) -> None:
    preview_url, preview_type = _first_preview(version_data)
    if preview_url and not preview_path.exists():
        _download_preview_media(client, preview_path, preview_url, preview_type)


def _download_preview_media(
    client: CivitaiClient,
    preview_path: Path,
    preview_url: str,
    preview_type: str,
) -> None:
    if preview_type == "video":
        client.download_video_first_frame_as_png(preview_url, preview_path)
        return
    client.download_image_as_png(preview_url, preview_path)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
