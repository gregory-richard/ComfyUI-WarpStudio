"""What a file is to the Civitai listing it was found in: the model itself, or a helper beside it.

A listing can hold more than its model: a checkpoint's page often carries the VAE,
the text encoder or a LoRA for that encoder as optional files. Such a file is found
by its hash like any other, but the listing's releases are releases of the model,
so none of them is a newer version of the helper.
"""

from __future__ import annotations

# Civitai's types of a file that is the model itself, in one precision or another.
MAIN_FILE_TYPES = {"Model", "Pruned Model", "Diffusion Model"}

# The listing types whose model belongs in each model folder.
TYPE_FIT = {
    "lora": {"LORA", "LoCon", "DoRA", "LyCORIS"},
    "checkpoint": {"Checkpoint"},
    "unet": {"Checkpoint"},
    "embedding": {"TextualInversion"},
    "vae": {"VAE"},
}


def is_helper_file(model_type: str, listing_type: object, files: object, sha256: str) -> bool:
    """Whether the user's file is a helper of the listing it is in, not its model.

    ``model_type`` is the folder it lies in, ``files`` what Civitai lists for its
    version now. Both signs are needed. A creator can upload a checkpoint's int8 build
    as "Other", and it still is that checkpoint; and a LoRA on a page its creator
    filed as a Checkpoint is the page's model when Civitai types it "Model".
    A file the version no longer lists is taken for the model, but for a VAE: what
    a page of another type offers as its model is never one.
    """
    fits = TYPE_FIT.get(model_type)
    if fits is None or not isinstance(listing_type, str) or not listing_type or listing_type in fits:
        return False
    mine = _file_with(files, sha256)
    if mine is None:
        return model_type == "vae"
    return mine.get("type") not in MAIN_FILE_TYPES


def _file_with(files: object, sha256: str) -> dict | None:
    wanted = sha256.strip().lower() if isinstance(sha256, str) else ""
    if not wanted or not isinstance(files, list):
        return None
    for entry in files:
        hashes = entry.get("hashes") if isinstance(entry, dict) else None
        value = hashes.get("SHA256") or hashes.get("sha256") if isinstance(hashes, dict) else ""
        if isinstance(value, str) and value.strip().lower() == wanted:
            return entry
    return None
