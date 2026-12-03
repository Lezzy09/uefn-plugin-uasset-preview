"""MCP tools for UAsset preview (intent-gated)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_INTENT = r"\b(uasset|umap|static\s*mesh|material\s*preview|texture\s*preview|mesh\s*preview)\b"
_UI_INTENT = (
    r"(?i)\b(umg|widgets?|wbp_?\w*|uw_\w*|wb_\w*|hud|ui|user\s*interface|interfaces?|menus?|"
    r"[ée]crans?|boutons?|buttons?|canvas)\b"
)


def _tool(api: Any, **kwargs: Any):
    """Prefer api.tool(listener=False); fall back on older hosts."""
    try:
        return api.tool(listener=False, **kwargs)
    except TypeError:
        return api.tool(**kwargs)


def _widget_file(widget: str) -> Path:
    """The .uasset of a Widget Blueprint: a project-relative path, an absolute path, or a
    /Game/... (or /<Island>/...) object path."""
    raw = (widget or "").strip().strip('"').replace("\\", "/")
    if not raw:
        raise ValueError("widget is required: e.g. Content/UI/WBP_Menu.uasset or /Game/UI/WBP_Menu")
    if raw.startswith("/") and not Path(raw).is_file():
        # Object path: /Mount/Folder/Name(.Name) -> Content/Folder/Name.uasset
        parts = raw.split(".", 1)[0].strip("/").split("/", 1)
        raw = "Content/" + (parts[1] if len(parts) == 2 else parts[0])
    if not raw.lower().endswith(".uasset"):
        raw += ".uasset"
    path = Path(raw)
    if path.is_absolute():
        return path
    from frontend.ui_web import project_files as pf

    return Path(pf.resolve_project_file_path(raw))


def register_tools(api: Any) -> None:
    @_tool(api, intent=_INTENT)
    def uasset_preview_info(relative_path: str) -> str:
        """Return cached/local preview metadata for a project .uasset (no auto-export)."""
        from backend.util.json_util import tool_json

        from .preview import preview_project_asset

        return tool_json(preview_project_asset(relative_path))

    @_tool(api, intent=_UI_INTENT)
    def umg_preview_image(widget: str, width: int = 1920, height: int = 1080, show_buttons: bool = False) -> Any:
        """See a Widget Blueprint (UMG UI / HUD) as the player would: returns a PNG of it drawn on a
        width x height screen. Use after building or changing a UI to check layout, text, colours,
        overlaps and cut-off text, then fix and look again.

        widget: project path (Content/UI/WBP_Menu.uasset), absolute path, or /Game/UI/WBP_Menu.
        show_buttons outlines every clickable button. Works without UEFN; save the widget in UEFN
        first so the .uasset on disk is current. Layout, colours and default texts come from the
        file; the answer's `trust` lists what is approximated (Fortnite fonts drawn with a narrower
        font, undecoded or low-res images). Verse logic is not run and widget switchers show their
        first page.
        """
        from .preview.service import _listener_online
        from .preview.umg_snapshot import render_widget_png

        try:
            file = _widget_file(widget)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"ok": False, "error": str(exc)})
        if not file.is_file():
            return json.dumps({"ok": False, "error": f"No Widget Blueprint file at {file}. Save it in UEFN, or check the path."})
        try:
            online = bool(_listener_online())
        except Exception:  # noqa: BLE001
            online = False
        result = render_widget_png(file, width=width, height=height, show_buttons=show_buttons, online=online)
        png = result.pop("png", None)
        if not result.get("ok") or not png:
            return json.dumps(result)

        from frontend.ui_web.tool_captures import save_capture_for_agents

        saved = save_capture_for_agents(png, prefix="umg_preview")
        if not saved.get("ok"):
            return json.dumps({"ok": False, "error": saved.get("error") or "Preview was not saved: no active chat."})
        result.update(
            path=saved.get("path"),
            media_url=saved.get("media_url"),
            hint="Read `trust` before judging the picture: it says what is exact and what is approximated. Image is returned as MCP content.",
        )
        text = json.dumps(result, ensure_ascii=False)
        saved_path = str(saved.get("path") or "")
        if saved_path and Path(saved_path).is_file():
            from mcp.server.fastmcp import Image

            return [text, Image(path=saved_path)]
        return text
