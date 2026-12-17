"""scripts/starwars_cards.py: Claude Code's way to the card API, with settings
from the environment, .claude/settings.local.json or .env (no export needed)."""
import importlib.util
import io
import json
import threading
from pathlib import Path

import pytest
from PIL import Image
from werkzeug.serving import make_server

from paperagent import config, create_app, db, demo, storage

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "starwars_cards.py"
spec = importlib.util.spec_from_file_location("starwars_cards", SCRIPT)
cards = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cards)


def test_settings_come_from_files_when_not_exported(tmp_path, monkeypatch):
    for k in cards.KEYS:
        monkeypatch.delenv(k, raising=False)
    (tmp_path / ".env").write_text("OTHER=1\nexport STARWARS_URL='https://kus.fly.dev/'\nSTARWARS_ADMIN_TOKEN=from-dotenv\n")
    got = cards.settings(tmp_path)
    assert got["STARWARS_URL"] == "https://kus.fly.dev" and got["STARWARS_ADMIN_TOKEN"] == "from-dotenv"
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.local.json").write_text(json.dumps({"env": {"STARWARS_ADMIN_TOKEN": "from-settings"}}))
    got = cards.settings(tmp_path)
    assert got["STARWARS_ADMIN_TOKEN"] == "from-settings" and got["source"]["STARWARS_URL"] == ".env"
    monkeypatch.setenv("STARWARS_ADMIN_TOKEN", "from-env")
    assert cards.settings(tmp_path)["STARWARS_ADMIN_TOKEN"] == "from-env"
    with pytest.raises(cards.ApiError, match="Add them to .env"):
        cards._need({"STARWARS_URL": "", "STARWARS_ADMIN_TOKEN": ""})


def test_against_a_running_dashboard(fresh_db, monkeypatch, tmp_path, capsys):
    pid = demo.seed(render_cards=False)
    keys = []
    for n in range(1, 4):
        out = io.BytesIO()
        Image.new("RGB", (1080, 1350), "white").save(out, "PNG")
        storage.put(f"cards/{pid}/card_{n:02d}.png", out.getvalue(), "image/png")
        keys.append(f"cards/{pid}/card_{n:02d}.png")
    db.update_paper(pid, card_paths=keys)
    storage.put(f"cards/{pid}/figma.html", b"<!doctype html><html>cards</html>", "text/html")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "pw")
    monkeypatch.setattr(config, "ADMIN_API_TOKEN", "tok-123")
    server = make_server("127.0.0.1", 0, create_app(start_scheduler=False))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("STARWARS_URL", f"http://127.0.0.1:{server.server_port}")
        monkeypatch.setenv("STARWARS_ADMIN_TOKEN", "tok-123")
        monkeypatch.setenv("NO_PROXY", "127.0.0.1")
        monkeypatch.setenv("no_proxy", "127.0.0.1")
        assert cards.main(["check"]) == 0
        assert cards.main(["info", "paper", str(pid)]) == 0
        assert '"cards": 3' in capsys.readouterr().out
        out = tmp_path / "cards.html"
        assert cards.main(["html", "paper", str(pid), str(out)]) == 0 and out.read_bytes().startswith(b"<!doctype html>")
        png = tmp_path / "card_02.png"
        Image.new("RGB", (1080, 1350), (200, 0, 0)).save(png)
        assert cards.main(["put", "paper", str(pid), "2", str(png), "--figma-url", "https://www.figma.com/design/AbCdEfGhIj1234/x"]) == 0
        assert db.get_paper(pid)["review"]["_card_edits"]["replaced"] == [2]
        monkeypatch.setenv("STARWARS_ADMIN_TOKEN", "wrong")
        assert cards.main(["info", "paper", str(pid)]) == 1
        err = capsys.readouterr().err
        assert "HTTP 403" in err and "wrong" not in err and "tok-123" not in err  # the token is never printed
    finally:
        server.shutdown()


def test_dashboard_address_falls_back_to_fly_toml(tmp_path, monkeypatch):
    for k in cards.KEYS:
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "fly.toml").write_text('app = "my-app"   # change to your app\'s name\n')
    got = cards.settings(tmp_path)
    assert got["STARWARS_URL"] == "https://my-app.fly.dev" and got["source"]["STARWARS_URL"] == "fly.toml"
    (tmp_path / ".env").write_text("STARWARS_URL=https://other.example\n")
    assert cards.settings(tmp_path)["STARWARS_URL"] == "https://other.example"  # files win over fly.toml


def test_figma_ready_cleans_what_html_to_figma_gets_wrong():
    html = """<html><head><style>
@font-face { font-family: "Pretendard"; font-weight: 600; src: url("data:font/woff2;base64,AAA") format("woff2"); }
@font-face { font-family: "Pretendard"; font-weight: 700; src: url("data:font/woff2;base64,BBB") format("woff2"); }
@font-face { font-family: "Mono"; font-weight: 500; src: url("data:font/woff2;base64,CCC") format("woff2"); }
body { font-family: "Pretendard", system-ui; } h2 { font-weight: 600; } .pg { font-family: "Mono", monospace; }
</style></head><body>
<section class="slide cover" id="card_01"><div class="cover-num" hidden=""><b>4 → 21</b><div>x</div></div>
<ol><li>one</li><li hidden=""><b>03</b><span>gone</span></li></ol><p>Mono and Pretendard stay in text</p></section>
<section class="slide" id="card_02"><p>handle<sup class="star">*</sup>로</p>
<p class="claim"><span class="m"><i style="--d: 1.95">읽을</i></span> <span class="m"><i style="--d: 2.02">가치가</i></span></p></section>
</body></html>"""
    out, changes = cards.figma_ready(html)
    assert changes == {"cards": 2, "hidden_removed": 2, "words_merged": 2, "marks_inlined": 1}
    assert "hidden" not in out and "4 → 21" not in out and "gone" not in out and "<li>one</li>" in out
    assert '<p class="claim">읽을 가치가</p>' in out
    assert 'handle<b style="color: var(--c); font-weight: 700">*</b>로' in out
    assert "AAA" not in out and "BBB" in out and "CCC" in out  # no 600 face: Noto Sans KR has none
    assert '"Pretendard"' not in out and '"Mono"' not in out and "font-weight: 600" not in out
    assert 'font-family: "Noto Sans KR", system-ui' in out and 'font-family: "JetBrains Mono", monospace' in out
    assert "Mono and Pretendard stay in text" in out  # only the CSS is renamed
