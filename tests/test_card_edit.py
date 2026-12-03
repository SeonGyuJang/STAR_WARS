"""Editing card news by hand: the Figma copy made at render time, uploads,
Figma import, the Claude Code token API, restoring the originals."""
import io
import re
from unittest import mock

import pytest
from PIL import Image

from paperagent import cardedit, config, create_app, db, demo, storage


def _png(color, size=(1080, 1350)):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


def _pixel(key):
    return Image.open(io.BytesIO(storage.get(key)[0])).convert("RGB").getpixel((5, 5))


def _admin():
    c = create_app(start_scheduler=False).test_client()
    c.environ_base["REMOTE_ADDR"] = "127.0.0.1"
    page = c.get("/").get_data(as_text=True)
    return c, re.search(r'name="csrf-token" content="([^"]+)"', page).group(1)


def test_render_stores_a_figma_copy(fresh_db):
    pid = demo.seed(render_cards=True)
    html = cardedit.figma_html("paper", pid).decode()
    assert html.startswith("<!doctype html>") and "<script" not in html
    assert html.count('data-name="card_') == len(db.get_paper(pid)["card_paths"]) == 10
    assert "data:font/woff2;base64," in html and "file://" not in html  # stands alone
    assert 'id="card_01"' in html and "data:image/png;base64," in html  # the figure is inlined


def test_upload_restore_and_rerender(fresh_db):
    pid = demo.seed(render_cards=False)
    keys = [storage.put(f"cards/{pid}/card_{n:02d}.png", _png((255, 255, 255)), "image/png") or f"cards/{pid}/card_{n:02d}.png"
            for n in range(1, 11)]
    db.update_paper(pid, card_paths=keys, card_videos={"10": f"cards/{pid}/card_10.mp4"})
    c, token = _admin()

    r = c.post(f"/admin/cards/paper/{pid}/upload", data={"_csrf": token, "images": [(io.BytesIO(_png((255, 0, 0))), "card_03.png"),
                                                                                      (io.BytesIO(_png((0, 0, 255), (540, 675))), "Card 10.jpg")]},
               content_type="multipart/form-data")
    assert r.status_code == 302
    assert _pixel(f"cards/{pid}/card_03.png") == (255, 0, 0) and _pixel(f"cards/{pid}/card_10.png") == (0, 0, 255)
    assert Image.open(io.BytesIO(storage.get(f"cards/{pid}/card_10.png")[0])).size == (1080, 1350)  # scaled to the card size
    p = db.get_paper(pid)
    assert p["review"]["_card_edits"]["replaced"] == [3, 10] and "10" not in p["card_videos"]  # the edited still replaces the video
    page = c.get(f"/paper/{pid}").get_data(as_text=True)
    assert "직접 고친 카드: <b>3, 10번</b>" in page and f"/files/card/{pid}/3?v=" in page  # new URLs for edited cards

    # one file and a chosen number; a file without a number is refused
    c.post(f"/admin/cards/paper/{pid}/upload", data={"_csrf": token, "number": "5", "images": [(io.BytesIO(_png((0, 255, 0))), "edited.png")]},
           content_type="multipart/form-data")
    assert _pixel(f"cards/{pid}/card_05.png") == (0, 255, 0)
    c.post(f"/admin/cards/paper/{pid}/upload", data={"_csrf": token, "images": [(io.BytesIO(_png((1, 1, 1))), "a.png"), (io.BytesIO(_png((1, 1, 1))), "b.png")]},
           content_type="multipart/form-data")
    assert db.get_paper(pid)["review"]["_card_edits"]["replaced"] == [3, 5, 10]
    c.post(f"/admin/cards/paper/{pid}/upload", data={"_csrf": token, "images": [(io.BytesIO(b"not an image"), "card_02.png")]},
           content_type="multipart/form-data")
    assert _pixel(f"cards/{pid}/card_02.png") == (255, 255, 255)  # nothing changed

    c.post(f"/admin/cards/paper/{pid}/restore", data={"_csrf": token})
    p = db.get_paper(pid)
    assert all(_pixel(f"cards/{pid}/card_{n:02d}.png") == (255, 255, 255) for n in (3, 5, 10))
    assert "_card_edits" not in p["review"] and p["card_videos"] == {"10": f"cards/{pid}/card_10.mp4"}


def test_figma_import(fresh_db, monkeypatch):
    pid = demo.seed(render_cards=False)
    keys = [storage.put(f"cards/{pid}/card_{n:02d}.png", _png((255, 255, 255)), "image/png") or f"cards/{pid}/card_{n:02d}.png"
            for n in range(1, 11)]
    db.update_paper(pid, card_paths=keys)
    monkeypatch.setattr(config, "FIGMA_TOKEN", "figd_test")
    doc = {"document": {"children": [{"type": "CANVAS", "children": [
        {"type": "FRAME", "id": "1:2", "name": "card_01"}, {"type": "FRAME", "id": "1:3", "name": "Card 02"},
        {"type": "FRAME", "id": "1:4", "name": "notes"}, {"type": "SECTION", "id": "1:5", "name": "cards", "children": [
            {"type": "FRAME", "id": "1:6", "name": "card_04"}]}]}]}}
    seen = []

    def fake(url, params=None, headers=None, **kw):
        seen.append((url, params, headers))
        if url.endswith("/files/AbCdEfGhIj1234"):
            return mock.Mock(json=lambda: doc)
        if url.endswith("/images/AbCdEfGhIj1234"):
            return mock.Mock(json=lambda: {"images": {i: f"https://s3.example/{i}.png" for i in params["ids"].split(",")}})
        return mock.Mock(content=_png((10, 20, 30)))

    monkeypatch.setattr(cardedit, "http_get", fake)
    url = "https://www.figma.com/design/AbCdEfGhIj1234/STAR-WARS?node-id=0-1"
    assert cardedit.import_figma("paper", pid, url) == [1, 2, 4]
    assert seen[0][2] == {"X-Figma-Token": "figd_test"} and seen[1][1]["ids"] == "1:2,1:3,1:6"
    assert _pixel(f"cards/{pid}/card_04.png") == (10, 20, 30) and _pixel(f"cards/{pid}/card_03.png") == (255, 255, 255)
    assert db.get_paper(pid)["review"]["_card_edits"]["figma_url"] == url
    with pytest.raises(cardedit.EditError):
        cardedit.figma_file_key("https://example.com/not-figma")
    monkeypatch.setattr(config, "FIGMA_TOKEN", "")
    with pytest.raises(cardedit.EditError, match="FIGMA_TOKEN"):
        cardedit.import_figma("paper", pid, url)


def test_claude_code_token_api(fresh_db, monkeypatch):
    pid = demo.seed(render_cards=False)
    keys = [storage.put(f"cards/{pid}/card_{n:02d}.png", _png((255, 255, 255)), "image/png") or f"cards/{pid}/card_{n:02d}.png"
            for n in range(1, 11)]
    db.update_paper(pid, card_paths=keys)
    storage.put(f"cards/{pid}/figma.html", b"<!doctype html><html></html>", "text/html")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    monkeypatch.setattr(config, "ADMIN_API_TOKEN", "secret-token")
    c = create_app(start_scheduler=False).test_client()
    auth = {"Authorization": "Bearer secret-token"}
    assert c.get(f"/api/admin/cards/paper/{pid}").status_code == 403  # no token: no access
    assert c.get(f"/api/admin/cards/paper/{pid}", headers={"Authorization": "Bearer wrong"}).status_code == 403
    info = c.get(f"/api/admin/cards/paper/{pid}", headers=auth).get_json()
    assert info["cards"] == 10 and info["figma_html"].endswith(f"/admin/cards/paper/{pid}/figma.html")
    assert c.get(f"/admin/cards/paper/{pid}/figma.html", headers=auth).data.startswith(b"<!doctype html>")
    assert c.get(f"/admin/cards/paper/{pid}/figma.html").status_code == 302  # visitors: login
    r = c.put(f"/api/admin/cards/paper/{pid}/7?figma_url=https://www.figma.com/design/AbCdEfGhIj1234/x", data=_png((9, 9, 9)), headers=auth)
    assert r.get_json() == {"replaced": [7]} and _pixel(f"cards/{pid}/card_07.png") == (9, 9, 9)
    assert c.put(f"/api/admin/cards/paper/{pid}/11", data=_png((9, 9, 9)), headers=auth).status_code == 400
    # the token opens only these endpoints, not the admin pages
    assert c.get("/settings", headers=auth).status_code == 302
    assert c.post(f"/admin/cards/paper/{pid}/restore", headers=auth).status_code in (302, 400)
    assert db.get_paper(pid)["review"]["_card_edits"]["replaced"] == [7]
    monkeypatch.setattr(config, "ADMIN_API_TOKEN", "")
    assert c.get(f"/api/admin/cards/paper/{pid}", headers={"Authorization": "Bearer "}).status_code == 403


def test_rerender_drops_hand_edits_but_keeps_the_figma_link(fresh_db):
    from paperagent import cardnews

    review = {"title_ko": "t", "_card_edits": {"replaced": [2], "figma_url": "https://www.figma.com/design/x"}}
    assert cardnews.drop_edits(review) == {"title_ko": "t", "_card_edits": {"figma_url": "https://www.figma.com/design/x"}}
    assert cardnews.drop_edits({"title_ko": "t", "_card_edits": {"replaced": [2]}}) == {"title_ko": "t"}
