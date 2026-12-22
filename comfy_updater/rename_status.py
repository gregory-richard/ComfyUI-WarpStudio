"""Whether the renamer can run: its AI, and an earlier rename that was interrupted."""

from __future__ import annotations

from typing import Callable, Optional

from . import local_ai, path_identity
from .comfy_queue import ComfyTextGenerator, comfy_base_url, has_text_generation, list_naming_models
from .naming_ai import SYSTEM_PROMPT
from .rename_apply import send2trash_available

RENAME_REASON_NO_TEXTGEN = "This ComfyUI has no Generate Text node. Update ComfyUI to use the renamer."
RENAME_REASON_NO_MODEL = "Choose a naming model in the settings, or download one."
JOURNAL_PENDING_ERROR = "An earlier rename was interrupted. Finish or undo it first."


def interrupted_rename(journal, job_manager) -> bool:
    """An interrupted rename waits for Finish or Undo. A running apply or recovery
    holds the journal too: that is the busy slot, which the job's start reports."""
    if journal is None or journal.pending() is None:
        return False
    return job_manager.get_active() is None and job_manager.held_by() is None


def journal_status(journal) -> dict:
    pending = journal.pending()
    if pending is None:
        return {"pending": False, "steps": 0}
    return {"pending": True, "steps": sum(1 for step in pending.get("steps", []) if not step.get("done"))}


def rename_status(config: dict, has_textgen: bool, models: list[str], journal, *, base_codes=None) -> dict:
    """What the Rename view needs before a dry run: can it run, and why not."""
    naming_model = str(config.get("namingModel") or "").strip()
    if naming_model in local_ai.KINDS:
        reason = local_ai.settings_problem(config)
    elif not has_textgen:
        reason = RENAME_REASON_NO_TEXTGEN
    elif not naming_model:
        reason = RENAME_REASON_NO_MODEL
    elif _model_key(naming_model) not in {_model_key(model) for model in models}:
        reason = f"The naming model {naming_model} is not in your text encoder folders, or its file can't write text."
    else:
        reason = ""
    return {
        "available": not reason,
        "reason": reason,
        "namingModels": list(models),
        "namingModel": naming_model,
        "journal": journal_status(journal),
        "baseCodes": base_codes.met() if base_codes is not None else {},
        "canRemoveDuplicates": send2trash_available(),
        # The panel's collision check compares names the way this PC's disks do.
        "caseSensitive": path_identity.CASE_SENSITIVE,
    }


def naming_setup(config: dict, journal) -> tuple[dict, Optional[Callable], str]:
    """The renamer's status, a maker of its AI (``make(should_stop)``) and the name its answers are saved under.

    No maker and "" when none is usable. Reads every text encoder's header or asks the
    user's AI server: not on the event loop. What the maker makes blocks on ComfyUI's
    own server: only for a job thread.
    """
    local = config.get("namingModel") in local_ai.KINDS
    models = [] if local else list_naming_models()
    status = rename_status(config, has_text_generation(), models, journal)
    if not status["available"]:
        return status, None, ""
    if local:
        model, problem = local_ai.find_model(config)

        def make(should_stop):
            return local_ai.LocalAIGenerator(
                comfy_base_url(), model, SYSTEM_PROMPT, problem=problem, should_stop=should_stop
            )

        return status, make, f"{config['namingModel']}:{model}"
    clip = _matching_model(config.get("namingModel", ""), models)
    return (
        status,
        lambda should_stop: ComfyTextGenerator(comfy_base_url(), clip, SYSTEM_PROMPT, should_stop=should_stop),
        clip,
    )


def naming_generator(config: dict, journal, should_stop) -> tuple[Optional[ComfyTextGenerator], str]:
    """The AI that names releases, with the name of its model; ``(None, "")`` when none is usable."""
    _status, make, clip = naming_setup(config, journal)
    return (make(should_stop), clip) if make else (None, "")


def _model_key(name: str) -> str:
    return str(name or "").replace("\\", "/").strip().lower()


def _matching_model(name: str, models: list[str]) -> str:
    """The listed spelling of the configured naming model (CLIPLoader checks it exactly)."""
    key = _model_key(name)
    return next((model for model in models if _model_key(model) == key), name)
