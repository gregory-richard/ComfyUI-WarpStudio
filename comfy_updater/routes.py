"""Registers the updater's HTTP routes, each group from its own ``routes_*`` module."""

from __future__ import annotations

from .naming_phase import NamingDeps
from .routes_check import _register_check_routes
from .routes_config import _register_config_routes
from .routes_jobs import _register_job_routes
from .routes_models import _register_model_action_routes
from .routes_rename import _register_rename_routes
from .routes_sources import _register_source_routes

try:
    from server import PromptServer
except ModuleNotFoundError:  # pragma: no cover - only outside ComfyUI
    PromptServer = None


_ROUTES_REGISTERED = False


def register_routes(
    config_store,
    updater_service,
    job_manager,
    archive_store,
    *,
    decisions=None,
    base_codes=None,
    answer_cache=None,
    journal=None,
    dry_runs=None,
    release_names=None,
) -> None:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED:
        return
    if PromptServer is None or not getattr(PromptServer, "instance", None):
        print("Civitai updater: PromptServer is not available, routes were not registered.")
        return

    routes = PromptServer.instance.routes
    rename_stores = (decisions, base_codes, answer_cache, journal)
    naming = None
    if None not in (*rename_stores, release_names):
        naming = NamingDeps(
            decisions=decisions,
            base_codes=base_codes,
            answer_cache=answer_cache,
            journal=journal,
            release_names=release_names,
        )
    _register_config_routes(routes, config_store, updater_service)
    _register_job_routes(routes, config_store, updater_service, job_manager, archive_store, journal)
    _register_check_routes(routes, config_store, updater_service, job_manager, naming=naming, journal=journal)
    _register_source_routes(routes, config_store, job_manager)
    if None not in rename_stores:
        _register_rename_routes(routes, config_store, job_manager, *rename_stores, dry_runs)
        _register_model_action_routes(
            routes,
            config_store,
            job_manager,
            *rename_stores,
            updater_service=updater_service,
            release_names=release_names,
        )
    else:
        print(
            "Civitai updater: the renamer's stores are missing, so its routes and the"
            " download routes were not registered."
        )

    _ROUTES_REGISTERED = True
    print("Civitai updater: routes registered")
