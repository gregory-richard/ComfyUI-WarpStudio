"""Downloading the naming model into ComfyUI's text encoder folders."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from .constants import USER_AGENT

NAMING_MODEL_DOWNLOAD_JOB = "naming-model-download"
NAMING_MODEL_URL = (
    "https://huggingface.co/Comfy-Org/Qwen3.5/resolve/main/text_encoders/qwen3.5_9b_int8_convrot.safetensors"
)
NAMING_MODEL_FILENAME = "qwen3.5_9b_int8_convrot.safetensors"
_MB = 1024 * 1024


def _existing_naming_model(models: list) -> str:
    """A listed text encoder that already is the downloadable naming model (any subfolder)."""
    for model in models:
        if str(model).replace("\\", "/").rsplit("/", 1)[-1].lower() == NAMING_MODEL_FILENAME:
            return model
    return ""


def text_encoder_folders() -> list[Path]:
    try:
        import folder_paths  # type: ignore
    except ImportError:
        return []
    try:
        return [Path(path) for path in folder_paths.get_folder_paths("text_encoders")]
    except Exception:  # noqa: BLE001 - an older ComfyUI without the folder key
        return []


def _is_naming_model_url(url: str) -> bool:
    """Whether ``url`` is on Hugging Face over https, as the naming model's own address is."""
    if not isinstance(url, str) or "\\" in url:
        return False
    parts = urlsplit(url)
    return parts.scheme == "https" and parts.hostname == "huggingface.co" and not (parts.username or parts.password)


def download_naming_model(
    folder: Path,
    *,
    progress: Callable[[int, int, str], Any],
    control,
    http_get: Optional[Callable[..., Any]] = None,
    url: str = NAMING_MODEL_URL,
    filename: str = NAMING_MODEL_FILENAME,
    chunk_size: int = 8 * _MB,
) -> str:
    """Stream the naming model into ``folder`` through a ``.part`` file.

    Returns the file name, or "" when stopped. Never replaces an existing file.
    """
    if not _is_naming_model_url(url):
        raise ValueError(f"Refused to download the naming model from {url}")
    folder = Path(folder)
    target = folder / filename
    part = folder / (filename + ".part")
    if os.path.lexists(target):
        raise FileExistsError(f"{target} already exists")
    if http_get is None:
        import requests

        http_get = requests.get
    folder.mkdir(parents=True, exist_ok=True)
    stopped = False
    try:
        with http_get(url, stream=True, timeout=60, headers={"User-Agent": USER_AGENT}) as response:
            if not response.ok:
                raise OSError(f"The naming model download failed (HTTP {response.status_code} {response.reason}).")
            try:
                total = int(response.headers.get("Content-Length") or 0)
            except ValueError:
                total = 0
            written = 0
            with part.open("wb") as fh:
                for chunk in response.iter_content(chunk_size=chunk_size):
                    # Never paused: a stalled stream times out and the download is lost.
                    if control.is_cancelled():
                        stopped = True
                        break
                    if not chunk:
                        continue
                    fh.write(chunk)
                    written += len(chunk)
                    progress(
                        written // _MB,
                        total // _MB,
                        f"Downloading the naming model: {written // _MB} of {total // _MB} MB",
                    )
        if stopped:
            part.unlink(missing_ok=True)
            return ""
        if total and written != total:
            raise OSError(f"The naming model download stopped early ({written} of {total} bytes).")
        if os.path.lexists(target):
            raise FileExistsError(f"{target} already exists")
        part.rename(target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
    return filename
