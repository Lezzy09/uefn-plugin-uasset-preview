"""A Widget Blueprint drawn to a PNG, so a ducky can look at the UI it builds.

Same renderer as the panel's interactive preview (``ui/umg.html`` + ``ui/umg/engine.js``):
the page is made self-contained (media inlined as data URLs), its side panels hidden so
only the game screen is left, and a headless Edge / Chrome takes the screenshot.
No UEFN needed. Partial renderer: Verse logic, materials' shaders and cinematics are not
run (materials show from thumbnails).
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
UI_DIR = PLUGIN_ROOT / "ui"

_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".wav": "audio/wav"}
_RENDER_TIMEOUT_S = 25.0
_ATTEMPTS = 2
_MIN_SIDE, _MAX_SIDE = 320, 3840

_BROWSERS = (
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
)
_BROWSER_NAMES = ("msedge", "microsoft-edge", "google-chrome", "chrome", "chromium", "chromium-browser")

# Only the game screen: the toolbar, the side panel and the hover line are panel controls.
_SNAPSHOT_CSS = """<style>
.bar, .side, .hover, #banner { display: none !important; }
html, body { overflow: hidden; }
.stage { position: fixed !important; left: 0; top: 0; width: __W__px; height: __H__px; }
</style>"""
# Headless Chromium keeps some of --window-size for its own frame: the page is made taller
# than the screen asked for and the PNG is cropped back to the stage.
_FRAME_SLACK = 240


def find_browser() -> Optional[str]:
    """A Chromium browser that can take headless screenshots (Edge first: it ships with Windows)."""
    for raw in _BROWSERS:
        path = os.path.expandvars(raw)
        if "%" not in path and os.path.isfile(path):
            return path
    for name in _BROWSER_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def _inline_media(result: dict[str, Any], media_dir: Path) -> None:
    """Swap the panel's cache URLs for data URLs, so the page needs no server."""
    for asset in result["spec"]["assets"].values():
        url = asset.get("url")
        if not url or str(url).startswith("data:"):
            continue
        file = media_dir / Path(urlparse(url).path).name
        mime = _MIME.get(file.suffix.lower())
        if mime is None or not file.is_file():
            asset.pop("url", None)
            continue
        asset["url"] = f"data:{mime};base64," + base64.b64encode(file.read_bytes()).decode("ascii")


def standalone_html(result: dict[str, Any], media_dir: Path, *, snapshot: Optional[dict[str, Any]] = None) -> str:
    """The preview page with everything inlined. ``snapshot`` ({width, height, show_buttons})
    keeps only the game screen at that size, for a screenshot."""
    _inline_media(result, media_dir)
    html = (UI_DIR / "umg.html").read_text(encoding="utf-8")
    engine = (UI_DIR / "umg" / "engine.js").read_text(encoding="utf-8")
    html = html.replace('<script src="umg/engine.js"></script>', "<script>" + engine + "</script>")
    data = json.dumps(result, ensure_ascii=True).replace("<", "\\u003c")
    head = "<script>window.__offlineDemo=" + data + ";</script>"
    if snapshot:
        size = json.dumps([int(snapshot["width"]), int(snapshot["height"])])
        hints = "true" if snapshot.get("show_buttons") else "false"
        css = _SNAPSHOT_CSS.replace("__W__", str(int(snapshot["width"]))).replace("__H__", str(int(snapshot["height"])))
        head += css + (
            "<script>window.addEventListener('load',function(){var t=setInterval(function(){"
            "var e=window.__umg;if(!e)return;clearInterval(t);var s=" + size + ";"
            "if(!e.spec.custom_size)e.setViewport(s[0],s[1]);e.setHints(" + hints + ");},10);});</script>"
        )
    html = html.replace("</head>", head + "</head>")
    return html.replace('id="btn-details"', 'id="btn-details" hidden')


def _clamp(value: Any, default: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(_MIN_SIDE, min(_MAX_SIDE, n))


def _kill_tree(proc: subprocess.Popen) -> None:
    """Stop the browser and its child processes (they keep the profile folder open)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=False)
    else:
        proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _shot_ready(shot: Path) -> bool:
    try:
        return shot.stat().st_size > 0
    except OSError:
        return False


def _one_screenshot(html: str, width: int, height: int, browser: str, timeout: float) -> Optional[bytes]:
    with tempfile.TemporaryDirectory(prefix="ducky_umg_", ignore_cleanup_errors=True) as tmp:
        page = Path(tmp) / "widget.html"
        shot = Path(tmp) / "widget.png"
        page.write_text(html, encoding="utf-8")
        argv = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--mute-audio",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            f"--user-data-dir={Path(tmp) / 'profile'}",
            "--force-device-scale-factor=1",
            f"--window-size={width},{height + _FRAME_SLACK}",
            "--virtual-time-budget=5000",
            f"--screenshot={shot}",
            page.as_uri(),
        ]
        proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Headless Chromium sometimes hangs on exit after the PNG is written.
            _kill_tree(proc)
        if not _shot_ready(shot):
            return None
        try:
            return _crop_png(shot.read_bytes(), width, height)
        except OSError:  # cut off mid-write by the kill: try again
            return None


def screenshot_html(html: str, width: int, height: int, browser: str) -> bytes:
    """PNG bytes of ``html`` rendered at width x height by a headless Chromium (one retry)."""
    for _ in range(_ATTEMPTS):
        png = _one_screenshot(html, width, height, browser, _RENDER_TIMEOUT_S)
        if png:
            return png
    raise RuntimeError(f"The headless browser wrote no screenshot ({_ATTEMPTS} tries of {int(_RENDER_TIMEOUT_S)} s)")


def _crop_png(raw: bytes, width: int, height: int) -> bytes:
    """The top-left width x height of the screenshot: the stage, without the slack below."""
    import io

    from PIL import Image

    with Image.open(io.BytesIO(raw)) as image:
        if image.width < width or image.height < height:
            raise RuntimeError(f"The screenshot is {image.width}x{image.height}, smaller than the {width}x{height} asked")
        out = io.BytesIO()
        image.crop((0, 0, width, height)).save(out, format="PNG")
        return out.getvalue()


def _walk(node: Optional[dict[str, Any]]):
    if not node:
        return
    yield node
    for child in node.get("children") or []:
        yield from _walk(child)


def _short(asset_path: str) -> str:
    return asset_path.rsplit("/", 1)[-1].split(".", 1)[0]


def _trust_notes(spec: dict[str, Any]) -> dict[str, Any]:
    """What in the picture is exact and what is only approximated, so the model does not
    take an approximation for a bug (or miss a real one)."""
    fonts = sorted({str((n.get("props") or {}).get("font", {}).get("family") or "")
                    for n in _walk(spec.get("root")) if n.get("kind") == "TextBlock"} - {""})
    missing, low_res = [], []
    for key, asset in (spec.get("assets") or {}).items():
        if asset.get("kind") not in ("texture", "material"):
            continue
        if not asset.get("url"):
            missing.append(_short(key))
        elif asset.get("quality") != "full":
            low_res.append(_short(key))
    notes = {
        "reliable": "Widget positions, sizes, anchors, padding, alignment, stacking order, visibility, "
                    "texts' default values and colours come from the .uasset.",
        "fonts": (f"Fortnite fonts ({', '.join(fonts)}) are drawn with Segoe UI: real text is often wider "
                  "(up to ~45%). Do not conclude text fits or is cut off from this image alone."
                  if fonts else "No text."),
    }
    if missing:
        notes["missing_images"] = (f"Not decoded, drawn as a labelled grey box: {', '.join(missing)}. "
                                   "Open UEFN (listener on) and render again to get them.")
    if low_res:
        notes["approximate_images"] = (f"Shown from low-resolution asset thumbnails (materials' effects not run): "
                                       f"{', '.join(low_res)}.")
    return notes


def render_widget_png(
    file: Path,
    *,
    width: int = 1920,
    height: int = 1080,
    show_buttons: bool = False,
    online: bool = False,
) -> dict[str, Any]:
    """``{"ok", "png", "width", "height", "name", "media", "warnings", ...}`` for the Widget
    Blueprint at ``file`` (absolute path to its .uasset)."""
    from .umg_preview import _media_dir, build_preview

    result = build_preview(Path(file).resolve(), online=online)
    if not result.get("ok"):
        return {"ok": False, "error": result.get("error") or "Could not read the widget"}
    spec = result["spec"]
    if not spec.get("root"):
        return {"ok": False, "error": "This Widget Blueprint has an empty tree: nothing to draw."}
    if spec.get("custom_size") and spec.get("design_size"):
        width, height = spec["design_size"][0], spec["design_size"][1]
    width, height = _clamp(width, 1920), _clamp(height, 1080)
    browser = find_browser()
    if browser is None:
        return {"ok": False, "error": "No Edge or Chrome found to draw the widget (headless screenshot)."}
    html = standalone_html(result, _media_dir(), snapshot={"width": width, "height": height, "show_buttons": show_buttons})
    try:
        png = screenshot_html(html, width, height, browser)
    except (OSError, RuntimeError) as exc:
        return {"ok": False, "error": f"Could not draw the widget: {exc}"}
    return {
        "ok": True,
        "png": png,
        "trust": _trust_notes(spec),
        "name": spec.get("name"),
        "width": width,
        "height": height,
        "custom_size": bool(spec.get("custom_size")),
        "animations": [a.get("name") for a in spec.get("animations") or []],
        "media": result.get("media") or {},
        "warnings": list(spec.get("warnings") or []),
    }
