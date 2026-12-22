from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path
import threading

from .constants import SUPPORTED_MODEL_TYPES
from .sidecar import quarantine_corrupt_file, write_json


DEFAULT_CONFIG = {
    "apiKey": "",
    "cacheTtlMinutes": 240,
    "requestTimeoutSeconds": 30,
    "maxRetries": 4,
    "requestDelayMs": 120,
    "useComfyPaths": True,
    "useExtraModelPaths": True,
    "useCustomPaths": True,
    "treatSidecarsAsInstalled": True,
    "matureMode": "show",
    # The renamer's AI: a file in ComfyUI's text_encoders folders, named as
    # CLIPLoader's clip_name (relative path, subfolders included), or "@server" or
    # "@llama.cpp" for an AI ComfyUI can't run itself (local_ai.py).
    "namingModel": "",
    "namingServerUrl": "http://127.0.0.1:1234/v1",
    "namingServerModel": "",
    "llamaServerPath": "",
    "llamaModelPath": "",
    # Preview fallback sources, for files Civitai cannot serve.
    "fallbackCivarchive": False,
    "fallbackHuggingFace": ["malcolmrey"],
    "fallbackAiToolkitFolders": [],
    "fallbackOwnCreator": "",
    # A folder (e.g. a drive) old models are moved to, laid out like the models
    # folder. Only ever read; empty means no archive.
    "archiveFolder": "",
    "customPaths": {model_type: [] for model_type in SUPPORTED_MODEL_TYPES},
}

_NUMBER_RANGES = {
    "cacheTtlMinutes": (0, 10080),
    "requestTimeoutSeconds": (5, 300),
    "maxRetries": (0, 10),
    "requestDelayMs": (0, 3000),
}
_SWITCHES = (
    "useComfyPaths",
    "useExtraModelPaths",
    "useCustomPaths",
    "treatSidecarsAsInstalled",
    "fallbackCivarchive",
)
_TEXT_SETTINGS = (
    "namingModel",
    "namingServerUrl",
    "namingServerModel",
    "llamaServerPath",
    "llamaModelPath",
    "fallbackOwnCreator",
    "archiveFolder",
)

_HF_REPO_PATTERN = re.compile(r"^[A-Za-z0-9][\w.-]*(/[\w.-]+)?$")


class ConfigStore:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.config_path = self.data_dir / "config.json"
        self._config = deepcopy(DEFAULT_CONFIG)
        self._writable = True
        # Job threads (the naming-model download) and the server loop both save settings.
        self._lock = threading.RLock()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._load()

    def _load(self) -> None:
        if not self.config_path.is_file():
            self._save()
            return

        try:
            # Bytes let json detect UTF-8 with or without a BOM, UTF-16 and UTF-32.
            loaded = json.loads(self.config_path.read_bytes())
        except OSError as exc:
            # Unreadable, not corrupt: keep defaults in memory and never write
            # them back, or the panel's first settings sync would overwrite the
            # API key and custom paths.
            self._writable = False
            print(
                f"Civitai updater: could not read {self.config_path} ({exc}); using defaults for this session. "
                "Settings changes will not be saved until ComfyUI is restarted."
            )
            return
        except ValueError as exc:
            backup = quarantine_corrupt_file(self.config_path)
            print(
                f"Civitai updater: {self.config_path} is not valid JSON ({exc}). "
                f"It was moved to {backup} and default settings were written."
            )
            loaded = {}

        self._config = self._merged(loaded)
        self._save()

    def _merged(self, incoming: dict) -> dict:
        merged = deepcopy(DEFAULT_CONFIG)

        if not isinstance(incoming, dict):
            return merged

        for key in ("apiKey", "matureMode", *_NUMBER_RANGES, *_SWITCHES, *_TEXT_SETTINGS):
            if key in incoming:
                merged[key] = incoming[key]

        custom_paths = incoming.get("customPaths", {})
        if isinstance(custom_paths, dict):
            for model_type in SUPPORTED_MODEL_TYPES:
                val = custom_paths.get(model_type, [])
                if isinstance(val, list):
                    merged["customPaths"][model_type] = [
                        str(Path(path))
                        for path in val
                        if isinstance(path, str) and path.strip()
                    ]

        for key, (minimum, maximum) in _NUMBER_RANGES.items():
            merged[key] = _int_in_range(
                merged[key], default=DEFAULT_CONFIG[key], minimum=minimum, maximum=maximum
            )
        for key in _SWITCHES:
            merged[key] = bool(merged[key])
        if not isinstance(merged["apiKey"], str):
            merged["apiKey"] = ""
        if merged["matureMode"] not in ("show", "blur", "hide"):
            merged["matureMode"] = "show"
        for key in _TEXT_SETTINGS:
            if not isinstance(merged[key], str):
                merged[key] = DEFAULT_CONFIG[key]
            merged[key] = merged[key].strip()
        merged["fallbackOwnCreator"] = merged["fallbackOwnCreator"][:100]

        hf_repos = incoming.get("fallbackHuggingFace")
        if isinstance(hf_repos, list):
            merged["fallbackHuggingFace"] = _clean_hf_repos(hf_repos)
        folders = incoming.get("fallbackAiToolkitFolders")
        if isinstance(folders, list):
            merged["fallbackAiToolkitFolders"] = [
                str(Path(folder.strip()))
                for folder in folders
                if isinstance(folder, str) and folder.strip()
            ]

        return merged

    def _save(self) -> None:
        if self._writable:
            write_json(self.config_path, self._config)

    def get(self) -> dict:
        with self._lock:
            return deepcopy(self._config)

    def get_public(self) -> dict:
        cfg = self.get()
        cfg["hasApiKey"] = bool(cfg.get("apiKey", "").strip())
        cfg["apiKey"] = ""
        return cfg

    def update(self, incoming: dict) -> dict:
        incoming = incoming or {}
        with self._lock:
            merged = self._merged({**self._config, **incoming})
            if "customPaths" in incoming and isinstance(incoming["customPaths"], dict):
                current_custom = deepcopy(self._config.get("customPaths", {}))
                normalized_custom = self._merged({"customPaths": incoming["customPaths"]})["customPaths"]
                for model_type in SUPPORTED_MODEL_TYPES:
                    if model_type in incoming["customPaths"]:
                        current_custom[model_type] = normalized_custom[model_type]
                merged["customPaths"] = current_custom
            self._config = merged
            self._save()
            return self.get()


def _clean_hf_repos(values: list) -> list[str]:
    """Keep valid Hugging Face repo or author names, first spelling wins, case-insensitive dedupe."""
    seen: set[str] = set()
    cleaned: list[str] = []
    for value in values:
        if not isinstance(value, str):
            continue
        name = value.strip()
        if not _HF_REPO_PATTERN.match(name) or name.lower() in seen:
            continue
        seen.add(name.lower())
        cleaned.append(name)
    return cleaned


def _int_in_range(value, default: int, minimum: int, maximum: int) -> int:
    try:
        as_int = int(value)
    except (TypeError, ValueError, OverflowError):
        # OverflowError: JSON's 1e999 parses to inf, and int(inf) raises it.
        return default
    return max(minimum, min(maximum, as_int))
