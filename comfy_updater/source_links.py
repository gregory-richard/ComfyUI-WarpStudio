"""Which listing a model file belongs to: the same file found elsewhere, and linking one.

Civitai's hash lookup names one listing per file, the first upload, and that can
be a repost: the official Qwen-Image 2.1 int8 came back as 8stepmafia's. Here a
file's SHA256 is compared with the files of listings found by name on Civitai
and Hugging Face, so the user can choose, and a chosen link is checked to hold
the very file before it is written into the info file. Later scans keep it
(updater_service: a chosen source).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

from .base_types import type_of
from .civitai_client import CivitaiRequestError
from .fallback_hf import HF_BASE_NAMES, pick_repo_image
from .fallback_http import save_preview_png
from .fallback_types import SourceUnavailable
from .preview_fallback import MAX_DOWNLOAD_IMAGE_BYTES, SOURCE_TAG
from .sidecar import write_json

logger = logging.getLogger(__name__)

HF_SITE = "https://huggingface.co"
# ComfyUI's own repackaging of official models: looked in for every file.
COMFY_ORG = "Comfy-Org"
MAX_HF_REPOS = 32
MAX_CIVITAI_RESULTS = 20

_CIVITAI_HOSTS = ("civitai.com", "civitai.red", "civitai.green")
_HF_HOSTS = ("huggingface.co", "hf.co")
_HF_LINK = re.compile(r"(?:https?://)?(?:www\.)?(?:huggingface\.co|hf\.co)/([A-Za-z0-9][\w.-]*)/([\w.-]+)")
_HF_NOT_REPOS = frozenset({"datasets", "spaces", "models", "docs", "blog", "papers", "collections", "api"})
_REPO_PART = re.compile(r"^[A-Za-z0-9][\w.-]*$")
_IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
_TAIL = re.compile(r"\s*\([^()]+\)\s*$")


class LinkRefused(Exception):
    """The link names no listing, or a listing that does not hold this file."""


# Links


def parse_source_url(url: str) -> dict | None:
    """What a pasted link names: a Civitai model or version, or a Hugging Face repo or file.

    {"source": "civitai", "modelId", "versionId"} or {"source": "huggingface",
    "repo", "path"}; None for anything else.
    """
    text = (url or "").strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlparse(text)
    except ValueError:
        return None
    host = (parts.hostname or "").lower().removeprefix("www.")
    segments = [s for s in parts.path.split("/") if s]
    if host in _CIVITAI_HOSTS:
        query = parse_qs(parts.query)
        version = (query.get("modelVersionId") or [""])[0]
        if len(segments) >= 2 and segments[0] == "models" and segments[1].isdigit():
            return {"source": "civitai", "modelId": segments[1], "versionId": version if version.isdigit() else ""}
        if segments[:3] == ["api", "download", "models"] and len(segments) > 3 and segments[3].isdigit():
            # What Civitai's own Download button links to: the number is the version's.
            return {"source": "civitai", "modelId": "", "versionId": segments[3]}
        if "model-versions" in segments:
            index = segments.index("model-versions")
            if index + 1 < len(segments) and segments[index + 1].isdigit():
                return {"source": "civitai", "modelId": "", "versionId": segments[index + 1]}
        return None
    if host in _HF_HOSTS:
        if len(segments) < 2 or segments[0] in _HF_NOT_REPOS:
            return None
        owner, name = segments[0], segments[1]
        if not (_REPO_PART.match(owner) and _REPO_PART.match(name)):
            return None
        path = ""
        # /owner/repo/blob|resolve/<revision>/<path>
        if len(segments) >= 5 and segments[2] in ("blob", "resolve"):
            path = unquote("/".join(segments[4:]))  # the repo lists its files unquoted
        return {"source": "huggingface", "repo": f"{owner}/{name}", "path": path}
    return None


def hf_file_url(repo: str, path: str) -> str:
    return f"{HF_SITE}/{repo}/blob/main/{quote(path)}"


# Finding


def search_terms(file_name: str, info: dict | None) -> list[str]:
    """What the file is called, to search by: its listing's model name and its own name."""
    terms: list[str] = []
    model = info.get("model") if isinstance(info, dict) else None
    if isinstance(model, dict) and isinstance(model.get("name"), str):
        terms.append(model["name"])
    stem = _TAIL.sub("", Path(file_name).stem)
    parts = [part.strip() for part in stem.split(" - ") if part.strip()]
    # "creator - name - version": the name; a bare name is all of it.
    terms.append(parts[1] if len(parts) >= 2 else stem)
    seen: set[str] = set()
    out = []
    for term in terms:
        cleaned = " ".join(term.split())
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            out.append(cleaned)
    return out


def _hf_queries(terms: list[str]) -> list[str]:
    """Repo ids are hyphenated: "Qwen Image 2.1" is searched as Qwen-Image-2.1, and without its dots."""
    out: list[str] = []
    for term in terms:
        words = term.split()
        for candidate in ("-".join(words), "-".join(words).replace(".", ""), "-".join(words[:2])):
            if len(candidate) >= 3 and candidate.lower() not in (q.lower() for q in out):
                out.append(candidate)
    return out


def _hf_short_queries(terms: list[str]) -> list[str]:
    """The first word alone, as repo ids spell it ("flux.2", "flux2", "flux-2"): broad, so searched last."""
    out: list[str] = []
    for term in terms:
        first = term.split()[0] if term.split() else ""
        for candidate in (first, first.replace(".", ""), first.replace(".", "-")):
            if len(candidate) >= 4 and candidate.lower() not in (q.lower() for q in out):
                out.append(candidate)
    return out


def _sha_of(file: dict) -> str:
    hashes = file.get("hashes") if isinstance(file, dict) else None
    value = hashes.get("SHA256") if isinstance(hashes, dict) else ""
    return value.lower() if isinstance(value, str) else ""


def _civitai_entry(model: dict, version: dict, file: dict, client) -> dict:
    creator = model.get("creator") if isinstance(model.get("creator"), dict) else {}
    model_id = model.get("id") or version.get("modelId")
    return {
        "source": "civitai",
        "url": client.version_page_url(model_id, version.get("id")),
        "title": model.get("name") or "",
        "creator": creator.get("username") or "",
        "version": version.get("name") or "",
        "file": file.get("name") or "",
        "baseModel": version.get("baseModel") or "",
        "modelId": str(model_id or ""),
        "versionId": str(version.get("id") or ""),
        "published": (version.get("publishedAt") or "")[:10],
    }


def civitai_matches(client, sha: str, terms: list[str]) -> list[dict]:
    """Civitai listings holding this very file: the hash lookup's, and those found by name."""
    found: dict[str, dict] = {}

    def add_model(model: dict) -> None:
        for version in model.get("modelVersions") or []:
            if not isinstance(version, dict):
                continue
            for file in version.get("files") or []:
                if _sha_of(file) == sha:
                    entry = _civitai_entry(model, version, file, client)
                    found.setdefault(entry["versionId"], entry)

    try:
        hit = client.get_version_by_hash(sha.upper())
    except CivitaiRequestError:
        hit = None
    if isinstance(hit, dict) and hit.get("modelId"):
        # The hash lookup's own answer holds the file; the model page may list
        # that version without its files.
        model = client.get_model(hit["modelId"])
        model = model if isinstance(model, dict) else {"id": hit["modelId"], **(hit.get("model") or {})}
        file = next((f for f in hit.get("files") or [] if _sha_of(f) == sha), {})
        entry = _civitai_entry(model, hit, file, client)
        found[entry["versionId"]] = entry
        add_model(model)
    for term in terms:
        for model in client.search_models(term, limit=MAX_CIVITAI_RESULTS):
            if isinstance(model, dict):
                add_model(model)
    return list(found.values())


def _hf_links(text: str) -> list[str]:
    repos = []
    for owner, name in _HF_LINK.findall(text or ""):
        name = name.rstrip(".")
        if owner.lower() not in _HF_NOT_REPOS and f"{owner}/{name}" not in repos:
            repos.append(f"{owner}/{name}")
    return repos


def hf_repo_guesses(http, terms: list[str], descriptions: list[str], authors: list[str]) -> list[str]:
    """Repos that may hold the file: linked from its listings, then found by name.

    Searched by name everywhere, among ComfyUI's own repackagings (Comfy-Org)
    and the authors set for the Hugging Face fallback. Each guess costs one
    request to check, so there are at most MAX_HF_REPOS.
    """
    repos: list[str] = []

    def add(repo: str) -> None:
        if repo and repo.lower() not in (r.lower() for r in repos) and len(repos) < MAX_HF_REPOS:
            repos.append(repo)

    for text in descriptions:
        for repo in _hf_links(text):
            add(repo)
    owners = [COMFY_ORG] + [a for a in authors if isinstance(a, str) and a and "/" not in a]
    searches = []
    for query in _hf_queries(terms):
        searches += [f"search={quote(query)}"] + [f"author={quote(owner)}&search={quote(query)}" for owner in owners]
    # "flux.2 vae" is in no repo's name: the official repos are found by "flux.2".
    for query in _hf_short_queries(terms):
        searches += [f"author={quote(owner)}&search={quote(query)}" for owner in owners]
        searches.append(f"search={quote(query)}")
    for search in searches:
        if len(repos) >= MAX_HF_REPOS:
            break
        try:
            listing = http.get_json(f"{HF_SITE}/api/models?{search}&sort=downloads&limit=8")
        except SourceUnavailable:
            continue
        for model in listing if isinstance(listing, list) else []:
            if isinstance(model, dict):
                add(model.get("id") or model.get("modelId") or "")
    for entry in authors:
        if isinstance(entry, str) and "/" in entry:
            add(entry)
    return repos


def _hf_repo(http, repo: str) -> dict | None:
    try:
        data = http.get_json(f"{HF_SITE}/api/models/{repo}?blobs=true")
    except SourceUnavailable:
        return None
    return data if isinstance(data, dict) else None


def _hf_files(data: dict) -> list[dict]:
    return [s for s in data.get("siblings") or [] if isinstance(s, dict) and isinstance(s.get("rfilename"), str)]


def _hf_sha(sibling: dict) -> str:
    lfs = sibling.get("lfs")
    value = lfs.get("sha256") if isinstance(lfs, dict) else ""
    return value.lower() if isinstance(value, str) else ""


def _hf_base(data: dict) -> str:
    """A repo card's base model, as Civitai names it when the types know it."""
    card = data.get("cardData") if isinstance(data.get("cardData"), dict) else {}
    bases = card.get("base_model")
    bases = [bases] if isinstance(bases, str) else bases if isinstance(bases, list) else []
    for base in bases:
        if not isinstance(base, str):
            continue
        named = HF_BASE_NAMES.get(base.lower())
        if named:
            return named
        found = _file_type(base.split("/")[-1].replace("-", " "))
        if found is not None:
            return _civitai_name(found)
    return _base_from_repo_name(str(data.get("id") or ""))


def _base_from_repo_name(repo: str) -> str:
    """A base model's own repo names no base: its name does ("FLUX.2-klein-9b-fp8" is Flux.2 Klein 9B).

    Trailing words (fp8, bf16, a quant) are dropped one by one down to two words;
    the first name a type knows wins. When none does, the name is read again
    without "image", which BFL writes into "FLUX 3 Image Klein".
    """
    named = HF_BASE_NAMES.get(repo.lower())
    if named:
        return named
    words = repo.split("/")[-1].replace("-", " ").replace("_", " ").split()
    plain = [word for word in words if word.lower() != "image"]
    for name in (words, plain) if plain != words else (words,):
        for size in range(len(name), 1, -1):
            found = _file_type(" ".join(name[:size]))
            if found is not None:
                return _civitai_name(found)
    return ""


def _file_type(name: str):
    """The type a name gives a file: never an online-only one, since a file is downloadable."""
    found = type_of(name)
    return found if found is not None and found.local else None


def _civitai_name(found) -> str:
    """The base as Civitai spells it ("ZImageTurbo"), which an info file carries; not the label."""
    return found.bases[0] if found.bases else found.label


def _hf_entry(repo: str, data: dict, sibling: dict) -> dict:
    path = sibling["rfilename"]
    return {
        "source": "huggingface",
        "url": hf_file_url(repo, path),
        "title": repo.split("/", 1)[1],
        "creator": repo.split("/", 1)[0],
        "version": "",
        "file": path,
        "baseModel": _hf_base(data),
        "repo": repo,
        "published": (data.get("lastModified") or "")[:10],
    }


def hf_matches(http, sha: str, repos: list[str]) -> list[dict]:
    """Files in these repos with this very SHA256 (Hugging Face lists it for every LFS file)."""
    found: dict[str, dict] = {}
    for repo in repos:
        data = _hf_repo(http, repo)
        if not data:
            continue
        for sibling in _hf_files(data):
            if _hf_sha(sibling) == sha:
                # A renamed repo answers under its new id: the same file, found twice.
                entry = _hf_entry(data.get("id") or repo, data, sibling)
                found.setdefault(entry["url"], entry)
    return list(found.values())


def linked_record(info: dict | None) -> dict:
    """The info file's ``extensions.linked``: the source the user chose for this file, or {}."""
    extensions = info.get("extensions") if isinstance(info, dict) else None
    record = extensions.get("linked") if isinstance(extensions, dict) else None
    return record if isinstance(record, dict) else {}


def mark_current(matches: list[dict], info: dict | None) -> list[dict]:
    """Flag the match the info file names now: its Civitai version, else the linked or found URL."""
    version = str(info.get("id") or "") if isinstance(info, dict) else ""
    linked = linked_record(info).get("url") or ""
    extensions = info.get("extensions") if isinstance(info, dict) else None
    fallback = extensions.get("fallback") if isinstance(extensions, dict) else None
    found_url = fallback.get("url") if isinstance(fallback, dict) else ""
    for match in matches:
        match["current"] = bool(
            (match["source"] == "civitai" and version and match.get("versionId") == version)
            or (match["source"] == "huggingface" and match["url"] in (linked, found_url))
        )
    return matches


# Linking


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _linked(source: str, url: str, sha: str) -> dict:
    return {"source": source, "url": url, "sha256": sha, "linkedAt": _now()}


def civitai_info(client, target: dict, sha: str, url: str) -> dict:
    """The info file for a Civitai version holding this file; LinkRefused when none does."""
    version_id = target.get("versionId") or ""
    if version_id:
        version = client.get_version(version_id)
        if not isinstance(version, dict):
            raise LinkRefused("Civitai has no such version.")
    else:
        model = client.get_model(target.get("modelId") or "")
        if not isinstance(model, dict):
            raise LinkRefused("Civitai has no such model.")
        holding = next(
            (
                v
                for v in model.get("modelVersions") or []
                if isinstance(v, dict) and any(_sha_of(f) == sha for f in v.get("files") or [])
            ),
            None,
        )
        if holding is None:
            raise LinkRefused("No version of this Civitai model holds your file.")
        version = client.get_version(holding.get("id"))
        if not isinstance(version, dict):
            raise LinkRefused("Civitai did not answer for that version.")
    files = [f for f in version.get("files") or [] if isinstance(f, dict)]
    mine = [f for f in files if _sha_of(f) == sha]
    if not mine:
        raise LinkRefused("That Civitai version does not hold your file (its hash is not there).")
    info = dict(version)
    # The file itself first: the info file's first file is the one it describes.
    info["files"] = mine + [f for f in files if f not in mine]
    info["files"][0] = {**info["files"][0], "hashes": {**(info["files"][0].get("hashes") or {}), "SHA256": sha.upper()}}
    info["extensions"] = {
        "source": SOURCE_TAG,
        "updatedAt": _now(),
        "linked": _linked("civitai", url or client.version_page_url(version.get("modelId"), version.get("id")), sha),
    }
    return info


def hf_info(http, target: dict, sha: str, file_name: str) -> tuple[dict, str]:
    """The info file for a Hugging Face file holding these bytes, and the repo image to show.

    LinkRefused when the repo has no such file. Written like a fallback find
    (no Civitai ids), so cards show it as found on Hugging Face.
    """
    repo = target["repo"]
    data = _hf_repo(http, repo)
    if not data:
        raise LinkRefused("Hugging Face has no such public repo.")
    siblings = _hf_files(data)
    wanted = target.get("path") or ""
    sibling = next(
        (s for s in siblings if _hf_sha(s) == sha and (not wanted or s["rfilename"] == wanted)),
        None,
    )
    if sibling is None:
        raise LinkRefused(
            "That file on Hugging Face is not your file (its hash differs)." if wanted
            else "No file in that Hugging Face repo is your file."
        )
    entry = _hf_entry(data.get("id") or repo, data, sibling)
    images = [s["rfilename"] for s in siblings if s["rfilename"].lower().endswith(_IMAGE_SUFFIXES)]
    image = pick_repo_image(sibling["rfilename"], images) if images else None
    image_url = f"{HF_SITE}/{entry['repo']}/resolve/main/{quote(image)}" if image else ""
    info = {
        "id": "",
        "modelId": "",
        "name": PurePosixPath(sibling["rfilename"]).stem,
        "baseModel": entry["baseModel"],
        "model": {"name": entry["title"].replace("-", " ").replace("_", " "), "nsfw": False},
        "creator": {"username": entry["creator"]},
        "files": [{"name": PurePosixPath(sibling["rfilename"]).name, "hashes": {"SHA256": sha.upper()}}],
        "images": [{"url": image_url, "type": "image", "nsfwLevel": 0}] if image_url else [],
        "extensions": {
            "source": SOURCE_TAG,
            "fallback": {"source": "huggingface", "url": entry["url"], "foundAt": _now()},
            "linked": _linked("huggingface", entry["url"], sha),
        },
    }
    return info, image_url


def _swap_preview(tmp: Path, preview_path: Path) -> None:
    """Put the new picture in place; the old one stays while another program has it open."""
    try:
        tmp.replace(preview_path)
    except OSError as exc:
        logger.warning("Could not replace %s: %s", preview_path, exc)
        tmp.unlink(missing_ok=True)


def write_link(
    *, client, http, target: dict, sha: str, url: str, info_path: Path, preview_path: Path, file_name: str
) -> dict:
    """Write the chosen listing into the info file and swap the preview for its picture.

    The old preview stays when the new listing has no picture to show.
    """
    if target["source"] == "civitai":
        info = civitai_info(client, target, sha, url)
        write_json(info_path, info)
        images = [i for i in info.get("images") or [] if isinstance(i, dict) and i.get("url")]
        if images:
            first = images[0]
            tmp = preview_path.with_suffix(".tmp.png")
            ok = (
                client.download_video_first_frame_as_png(first["url"], tmp)
                if first.get("type") == "video"
                else client.download_image_as_png(first["url"], tmp)
            )
            if ok and tmp.exists():
                _swap_preview(tmp, preview_path)
            else:
                tmp.unlink(missing_ok=True)
        return info
    info, image_url = hf_info(http, target, sha, file_name)
    write_json(info_path, info)
    if image_url:
        try:
            data = http.download(image_url, max_bytes=MAX_DOWNLOAD_IMAGE_BYTES)
        except SourceUnavailable:
            data = None
        if data:
            tmp = preview_path.with_suffix(".tmp.png")
            if save_preview_png(data, tmp):
                _swap_preview(tmp, preview_path)
            tmp.unlink(missing_ok=True)
    return info


def as_payload(entries: list[dict]) -> list[dict[str, Any]]:
    """Civitai's first, the current one first of all; then Hugging Face."""
    return sorted(entries, key=lambda e: (not e.get("current"), e["source"] != "civitai", e.get("published") or ""))
