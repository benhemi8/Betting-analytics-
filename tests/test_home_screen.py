"""Add to home screen: icons from Benjamin's logo, the web app manifest, iPhone tags and the iOS steps button."""
import json
import struct

from app import app


def test_manifest_lists_icons_that_load():
    c = app.test_client()
    r = c.get("/manifest.webmanifest")
    assert r.status_code == 200 and r.mimetype == "application/manifest+json"
    m = json.loads(r.data)
    assert m["display"] == "standalone" and m["start_url"] == "/" and m["short_name"] == "Linework"
    sizes = set()
    for icon in m["icons"]:
        path = icon["src"].split("?")[0]
        ir = c.get(path)
        assert ir.status_code == 200 and ir.mimetype == "image/png", path
        sizes.add(icon["sizes"])
    assert {"192x192", "512x512"} <= sizes
    assert any(i.get("purpose") == "maskable" for i in m["icons"])


def test_icon_files_have_the_right_sizes():
    for f, n in [("static/apple-touch-icon.png", 180), ("static/icons/icon-192.png", 192),
                 ("static/icons/icon-512.png", 512), ("static/icons/icon-maskable-512.png", 512)]:
        with open(f, "rb") as fh:  # read the PNG header directly; CI has no Pillow
            head = fh.read(26)
        assert head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR", f
        w, h = struct.unpack(">II", head[16:24])
        assert (w, h) == (n, n), f
        assert head[25] == 2, f  # color type 2 = RGB, no transparency (iOS fills transparency with black)


def test_pages_have_iphone_tags_and_steps_button():
    html = app.test_client().get("/").data.decode()
    assert 'rel="apple-touch-icon"' in html and 'rel="manifest" href="/manifest.webmanifest"' in html
    assert '<meta name="apple-mobile-web-app-title" content="Linework">' in html
    assert '<summary>How to add to iOS</summary>' in html
    assert "Add to Home Screen" in html
    for path in ("/team/KC", "/record", "/players"):
        assert "How to add to iOS" in app.test_client().get(path).data.decode(), path


def test_root_apple_touch_icon_paths():
    c = app.test_client()
    for p in ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png"):
        r = c.get(p)
        assert r.status_code == 200 and r.mimetype == "image/png", p
