"""A Widget Blueprint drawn to a PNG for the duckies (umg_preview_image)."""

import base64
import io
import json

import pytest
from PIL import Image

from . import umg_snapshot as snap


def _png(w, h, color=(255, 0, 0, 255)):
    out = io.BytesIO()
    Image.new("RGBA", (w, h), color).save(out, "PNG")
    return out.getvalue()


def _result(url):
    return {"ok": True, "spec": {"name": "WBP_X", "root": {"kind": "canvas"}, "assets": {"/Game/T": {"kind": "texture", "url": url}}}}


def test_snapshot_page_is_self_contained_and_keeps_only_the_stage(tmp_path):
    (tmp_path / "abc.png").write_bytes(_png(2, 2))
    html = snap.standalone_html(_result("http://127.0.0.1:1/plugin-ui/x/cache/umg/abc.png"), tmp_path,
                                snapshot={"width": 1280, "height": 720, "show_buttons": True})
    assert '<script src="umg/engine.js"></script>' not in html
    assert "127.0.0.1" not in html and "data:image/png;base64," in html
    assert ".side" in html and "width: 1280px; height: 720px" in html
    assert "e.setViewport(s[0],s[1]);e.setHints(true)" in html
    assert json.dumps([1280, 720]) in html


def test_a_missing_media_file_is_dropped_not_left_pointing_at_the_server(tmp_path):
    result = _result("http://127.0.0.1:1/plugin-ui/x/cache/umg/gone.png")
    snap.standalone_html(result, tmp_path)
    assert "url" not in result["spec"]["assets"]["/Game/T"]


def test_crop_keeps_the_stage_and_refuses_a_short_shot():
    raw = snap._crop_png(_png(1920, 1300), 1920, 1080)
    with Image.open(io.BytesIO(raw)) as image:
        assert image.size == (1920, 1080)
    with pytest.raises(RuntimeError):
        snap._crop_png(_png(1920, 900), 1920, 1080)


def test_sizes_are_clamped():
    assert snap._clamp("x", 1920) == 1920
    assert snap._clamp(10, 1920) == snap._MIN_SIDE
    assert snap._clamp(99999, 1080) == snap._MAX_SIDE


def test_render_reports_a_widget_it_cannot_read(monkeypatch, tmp_path):
    from . import umg_preview

    monkeypatch.setattr(umg_preview, "build_preview", lambda *_a, **_k: {"ok": False, "error": "bad package"})
    assert snap.render_widget_png(tmp_path / "W.uasset") == {"ok": False, "error": "bad package"}


def test_render_without_a_browser_says_so(monkeypatch, tmp_path):
    from . import umg_preview

    monkeypatch.setattr(umg_preview, "build_preview", lambda *_a, **_k: _result(""))
    monkeypatch.setattr(snap, "find_browser", lambda: None)
    out = snap.render_widget_png(tmp_path / "W.uasset")
    assert out["ok"] is False and "Edge or Chrome" in out["error"]


def test_a_custom_size_widget_is_drawn_at_its_design_size(monkeypatch, tmp_path):
    from . import umg_preview

    result = _result("")
    result["spec"].update(custom_size=True, design_size=[600, 400])
    seen = {}
    monkeypatch.setattr(umg_preview, "build_preview", lambda *_a, **_k: result)
    monkeypatch.setattr(umg_preview, "_media_dir", lambda: tmp_path)
    monkeypatch.setattr(snap, "find_browser", lambda: "browser")

    def shot(html, w, h, browser):
        seen.update(w=w, h=h)
        return base64.b64decode(base64.b64encode(_png(w, h)))

    monkeypatch.setattr(snap, "screenshot_html", shot)
    out = snap.render_widget_png(tmp_path / "W.uasset", width=1920, height=1080)
    assert out["ok"] and (out["width"], out["height"]) == (600, 400) == (seen["w"], seen["h"])


def test_trust_notes_name_what_is_approximated():
    spec = {
        "root": {"kind": "CanvasPanel", "children": [
            {"kind": "TextBlock", "props": {"font": {"family": "HeadingNow"}}, "children": []}]},
        "assets": {
            "/Game/T_Missing.T_Missing": {"kind": "texture"},
            "/Game/MI_Glow.MI_Glow": {"kind": "material", "url": "data:x", "quality": "thumbnail"},
            "/Game/T_Ok.T_Ok": {"kind": "texture", "url": "data:x", "quality": "full"},
        },
    }
    notes = snap._trust_notes(spec)
    assert "HeadingNow" in notes["fonts"] and "Segoe UI" in notes["fonts"]
    assert "T_Missing" in notes["missing_images"] and "T_Ok" not in notes["missing_images"]
    assert "MI_Glow" in notes["approximate_images"]
