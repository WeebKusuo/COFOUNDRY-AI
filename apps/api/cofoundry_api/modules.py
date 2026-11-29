"""Feature module registry.

Each entry is ``(import path, label)``. The module must expose:

* ``setup(container) -> None`` — builds its stores/services and attaches them to the container
  (and may call ``container.add_periodic``); called in list order, so later modules can use
  services of earlier ones;
* ``router: fastapi.APIRouter`` — mounted under ``/api/v1`` (paths relative to it).

Optional: ``webhook_router`` — mounted under ``/api/webhooks`` (outside the browser pipeline).
A module whose import fails is a startup error, never silently skipped.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import FastAPI

    from .container import Container

MODULES: list[str] = [
    "cofoundry_api.auth.routes",
    "cofoundry_api.profiles.module",
    "cofoundry_api.briefs.module",
    "cofoundry_api.resumes.module",
    "cofoundry_api.ai.module",
    "cofoundry_api.safety.blocks_module",
    "cofoundry_api.recommendations.module",
    "cofoundry_api.wallet.module",
    "cofoundry_api.billing.module",
    "cofoundry_api.payments.module",
    "cofoundry_api.interviews.module",
    "cofoundry_api.collaboration.module",
    "cofoundry_api.safety.module",
    "cofoundry_api.offers.module",
    "cofoundry_api.admin.module",
    "cofoundry_api.admin.billing",
]


def _load():
    return [importlib.import_module(path) for path in MODULES]


def setup_modules(container: Container) -> None:
    for mod in _load():
        setup = getattr(mod, "setup", None)
        if setup is not None:
            setup(container)


def mount_routers(app: FastAPI, api_prefix: str, webhook_prefix: str) -> None:
    for mod in _load():
        router = getattr(mod, "router", None)
        if router is not None:
            app.include_router(router, prefix=api_prefix)
        hooks = getattr(mod, "webhook_router", None)
        if hooks is not None:
            app.include_router(hooks, prefix=webhook_prefix)
