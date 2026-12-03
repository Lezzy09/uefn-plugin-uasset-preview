"""Resolve the active UEFN project slug for AppData cache isolation."""

from __future__ import annotations


def current_project_cache_slug() -> str:
    """Return ``project_slug`` for the panel's active project (or ``_no_project``)."""
    try:
        try:
            from backend.plugin_api import PanelSettings
        except ImportError:  # app older than backend.plugin_api
            from frontend.settings import PanelSettings
        try:
            from backend.plugin_api import project_slug
        except ImportError:  # app older than backend.plugin_api
            from frontend.ui_web.project_chats import project_slug

        root = (PanelSettings.load().uefn_project_root or "").strip()
        return project_slug(root)
    except Exception:
        return "_no_project"
