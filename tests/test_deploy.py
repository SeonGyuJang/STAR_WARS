"""Vercel + Supabase + GitHub Actions: the dashboard queues work, the worker
does it, files live in Supabase Storage, Postgres goes through the pooler."""
import json
import re
from unittest import mock

import pytest

from paperagent import config, create_app, db, jobs, pipeline, storage


@pytest.fixture()
def remote(monkeypatch, fresh_db):
    monkeypatch.setattr(config, "WORKER_MODE", "remote")
    return fresh_db


def test_dashboard_queues_runs_and_dispatches_the_worker(remote, monkeypatch):
    monkeypatch.setattr(config, "GITHUB_DISPATCH_TOKEN", "ghp_test")
    calls = []
    monkeypatch.setattr(jobs, "http_post", lambda url, **kw: calls.append((url, kw)) or mock.Mock())
    c = create_app(start_scheduler=False).test_client()
    c.environ_base["REMOTE_ADDR"] = "127.0.0.1"
    token = re.search(r'name="csrf-token" content="([^"]+)"', c.get("/").get_data(as_text=True)).group(1)
    with mock.patch("paperagent.agent.api_status", return_value={"ok": True}), \
            mock.patch.object(pipeline, "run") as run_now:
        c.post("/run", data={"_csrf": token})
        c.post("/run", data={"_csrf": token})  # the same request twice: one job
        c.post("/tech/run", data={"_csrf": token, "days": "7"})
    run_now.assert_not_called()  # nothing runs in the web process
    queued = db.pending_jobs()
    assert [(j["kind"], j["params"].get("tech_days")) for j in queued] == [("run", None), ("run", 7)]
    assert calls[0][0] == "https://api.github.com/repos/SeonGyuJang/STAR_WARS/actions/workflows/worker.yml/dispatches"
    assert calls[0][1]["json"] == {"ref": "main"} and calls[0][1]["headers"]["Authorization"] == "Bearer ghp_test"
    page = c.get("/settings").get_data(as_text=True)
    assert "작업 서버" in page and "대기" in page


def test_worker_does_the_queued_jobs_in_order(remote, monkeypatch):
    done = []
    db.add_job("run", {"trigger": "manual", "paper_ids": [3], "tech_only": False, "tech_ids": None})
    db.add_job("rerender", {"kind": "tech", "id": 9})
    db.add_job("trending", {})
    monkeypatch.setattr(pipeline, "run", lambda **kw: done.append(("run", kw)) or 1)
    monkeypatch.setattr(pipeline, "refresh_trending_only", lambda: done.append(("trending",)))
    monkeypatch.setattr(pipeline, "is_due", lambda: False)
    from paperagent import technews

    monkeypatch.setattr(technews, "rerender", lambda i: done.append(("rerender", i)))
    out = jobs.work(budget_minutes=1)
    assert out == {"jobs_done": 3, "jobs_failed": 0, "scheduled_run": False}
    assert done == [("run", {"trigger": "manual", "paper_ids": [3], "tech_only": False, "tech_ids": None}),
                    ("rerender", 9), ("trending",)]
    assert db.pending_jobs() == [] and all(j["status"] == "done" for j in db.recent_jobs())


def test_worker_waits_when_a_run_is_going_and_records_failures(remote, monkeypatch):
    db.add_job("run", {"trigger": "manual"})
    db.add_job("rerender", {"kind": "paper", "id": 1})
    monkeypatch.setattr(pipeline, "run", lambda **kw: None)  # another run is in progress
    monkeypatch.setattr(pipeline, "rerender_cards", mock.Mock(side_effect=RuntimeError("chromium crashed")))
    monkeypatch.setattr(pipeline, "is_due", lambda: False)
    out = jobs.work(budget_minutes=1)
    assert out["jobs_done"] == 0 and out["jobs_failed"] == 1
    statuses = {j["kind"]: (j["status"], j["error"]) for j in db.recent_jobs()}
    assert statuses["run"] == ("pending", None)  # left for later
    assert statuses["rerender"] == ("error", "chromium crashed")
    assert jobs.failed("rerender", kind="paper", id=1) == "chromium crashed"


def test_worker_runs_the_schedule_when_due(remote, monkeypatch):
    monkeypatch.setattr(pipeline, "is_due", lambda: True)
    monkeypatch.setattr(pipeline, "run", mock.Mock(return_value=5))
    assert jobs.work(budget_minutes=1)["scheduled_run"] is True
    pipeline.run.assert_called_once_with("schedule")


def test_rerender_is_a_job_in_remote_mode(remote, monkeypatch):
    from paperagent import demo

    pid = demo.seed(render_cards=False)
    db.update_paper(pid, card_paths=[f"cards/{pid}/card_01.png"])
    monkeypatch.setattr(jobs, "dispatch", lambda: False)
    c = create_app(start_scheduler=False).test_client()
    c.environ_base["REMOTE_ADDR"] = "127.0.0.1"
    token = re.search(r'name="csrf-token" content="([^"]+)"', c.get("/").get_data(as_text=True)).group(1)
    c.post(f"/paper/{pid}/rerender", data={"_csrf": token})
    assert jobs.pending("rerender", kind="paper", id=pid)
    assert "카드뉴스를 다시 만드는 중입니다" in c.get(f"/paper/{pid}").get_data(as_text=True)  # auto-reload notice
    job = db.pending_jobs()[0]
    db.claim_job(job["id"])
    db.finish_job(job["id"], error="no chromium")
    page = c.get(f"/paper/{pid}").get_data(as_text=True)
    assert "카드뉴스 생성 실패: no chromium" in page and "다시 만드는 중" not in page


class FakeSupabase:
    """Just enough of the Supabase Storage REST API."""

    def __init__(self):
        self.objects, self.buckets, self.headers = {}, set(), {}

    def _key(self, url, part):
        return url.split(f"/storage/v1/{part}/starwars/", 1)[1]

    def post(self, url, data=None, json=None, headers=None, timeout=None):
        from urllib.parse import unquote

        if url.endswith("/storage/v1/bucket"):
            self.buckets.add(json["id"])
            return mock.Mock(ok=True, status_code=200)
        if "/object/list/" in url:
            prefix = json["prefix"] + "/" if json["prefix"] else ""
            names = {}
            for k in self.objects:
                if k.startswith(prefix):
                    rest = k[len(prefix):]
                    head = rest.split("/", 1)[0]
                    names[head] = None if "/" in rest else "file-id"
            rows = [{"name": n, "id": i} for n, i in sorted(names.items())]
            return mock.Mock(ok=True, status_code=200, json=lambda: rows)
        if "/object/sign/" in url:
            key = unquote(self._key(url, "object/sign"))
            return mock.Mock(ok=True, status_code=200, json=lambda: {"signedURL": f"/object/sign/starwars/{key}?token=t"})
        if "starwars" not in self.buckets:
            return mock.Mock(ok=False, status_code=404, text='{"error":"Bucket not found"}')
        self.objects[unquote(self._key(url, "object"))] = (data, headers["Content-Type"])
        return mock.Mock(ok=True, status_code=200)

    def get(self, url, timeout=None):
        from urllib.parse import unquote

        if "/object/info/" in url:
            key = unquote(self._key(url, "object/info"))
            return mock.Mock(ok=key in self.objects, status_code=200 if key in self.objects else 404,
                             json=lambda: {"updated_at": "2026-12-03T00:00:00Z"})
        key = unquote(self._key(url, "object"))
        if key not in self.objects:
            return mock.Mock(status_code=400, ok=False)
        data, ctype = self.objects[key]
        return mock.Mock(status_code=200, ok=True, content=data, headers={"Content-Type": ctype}, raise_for_status=lambda: None)

    def delete(self, url, json=None, timeout=None):
        for k in json["prefixes"]:
            self.objects.pop(k, None)
        return mock.Mock(ok=True, status_code=200)


def test_supabase_storage(monkeypatch, fresh_db):
    fake = FakeSupabase()
    monkeypatch.setattr(config, "STORAGE_BACKEND", "supabase")
    monkeypatch.setattr(config, "SUPABASE_URL", "https://proj.supabase.co")
    monkeypatch.setattr(storage, "_sb", lambda: fake)
    storage.put("cards/3/card_01.png", b"png1", "image/png")  # makes the private bucket on the first upload
    assert fake.buckets == {"starwars"}
    storage.put("cards/3/original/card_01.png", b"orig", "image/png")
    storage.put("cards/3/card_10.mp4", b"mp4", "video/mp4")
    storage.put("cards/30/card_01.png", b"other", "image/png")
    assert storage.get("cards/3/card_01.png") == (b"png1", "image/png") and storage.get("cards/3/nope.png") is None
    assert storage.exists("cards/3/card_10.mp4") and not storage.exists("cards/3/nope.png")
    assert storage.stored_at("cards/3/card_01.png") == "2026-12-03T00:00:00Z"
    assert storage.signed_url("cards/3/card_10.mp4") == "https://proj.supabase.co/storage/v1/object/sign/starwars/cards/3/card_10.mp4?token=t"
    storage.delete_prefix("cards/3/")  # walks folders, leaves cards/30 alone
    assert sorted(fake.objects) == ["cards/30/card_01.png"]

    # videos and ZIPs go out as signed links (a Vercel function answers at most 4.5 MB)
    from paperagent import demo

    pid = demo.seed(render_cards=False)
    storage.put(f"cards/{pid}/card_01.png", b"\x89PNG", "image/png")
    storage.put(f"cards/{pid}/card_10.mp4", b"mp4", "video/mp4")
    db.update_paper(pid, card_paths=[f"cards/{pid}/card_01.png"], card_videos={"10": f"cards/{pid}/card_10.mp4"})
    c = create_app(start_scheduler=False).test_client()
    c.environ_base["REMOTE_ADDR"] = "127.0.0.1"
    r = c.get(f"/files/card/{pid}/10.mp4")
    assert r.status_code == 302 and r.headers["Location"].startswith("https://proj.supabase.co/storage/v1/object/sign/")
    assert c.get(f"/files/card/{pid}/1").data == b"\x89PNG"  # card images are served directly
    z = c.get(f"/files/cards/{pid}.zip")
    assert z.status_code == 302 and "download=cardnews-" in z.headers["Location"] and any(k.startswith("exports/") for k in fake.objects)


def test_postgres_through_the_supabase_pooler(monkeypatch):
    made = {}
    monkeypatch.setattr(db, "create_engine", lambda url, **kw: made.update(url=url, **kw) or mock.Mock())
    monkeypatch.setattr(db, "_engine", None)
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres.abc:pw@aws-0-ap-northeast-2.pooler.supabase.com:6543/postgres")
    db.engine()
    assert made["url"].startswith("postgresql+psycopg://") and made["connect_args"] == {"prepare_threshold": None}
    assert made["poolclass"] is db.NullPool
    monkeypatch.setattr(db, "_engine", None)


def test_secret_key_is_stable_without_one(monkeypatch):
    import importlib

    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.setenv("ADMIN_PASSWORD", "pw")
    monkeypatch.setenv("DATABASE_URL", "postgresql://x")
    a = config._secret_key()
    assert a == config._secret_key() and a != "change-me" and "pw" not in a


def test_fly_runs_everything_in_one_machine(monkeypatch, fresh_db):
    """On Fly.io: health check, https links behind the proxy, and a run cut off by a deploy is freed at start."""
    monkeypatch.setattr(config, "ON_FLY", True)
    monkeypatch.setattr(config, "WORKER_MODE", "local")
    run_id = db.start_run("schedule")  # left 'running' by the machine that was replaced
    app = create_app(start_scheduler=False)
    assert db.get_run(run_id)["status"] == "aborted" and not pipeline.is_running()
    c = app.test_client()
    r = c.get("/healthz")
    assert r.status_code == 200 and r.data == b"ok"
    r = c.get("/login", headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "starwars.fly.dev"})
    assert r.status_code == 200
    from werkzeug.middleware.proxy_fix import ProxyFix

    assert isinstance(app.wsgi_app, ProxyFix) and app.wsgi_app.x_for == 0  # client IPs are not trusted from headers


def test_fly_files_are_consistent():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    fly = (root / "fly.toml").read_text()
    assert 'auto_stop_machines = "off"' in fly and "min_machines_running = 1" in fly and 'path = "/healthz"' in fly
    assert 'release_command = "python -m paperagent initdb"' in fly
    docker = (root / "Dockerfile").read_text()
    assert "playwright install --with-deps chromium" in docker and '"-w", "1"' in docker and "wsgi:app" in docker
    assert not (root / ".github" / "workflows" / "worker.yml").exists()  # no hourly job failing without secrets


def test_pasted_connection_strings_are_repaired(monkeypatch):
    """The live deploy failed on '[password with @]': the brackets stay from Supabase's
    [YOUR-PASSWORD] and an @ in the password moved the host. Both are fixed when read."""
    from sqlalchemy.engine import make_url

    cases = {
        "postgresql://postgres:[pa@ss:Top1/2#3?x]@db.abc.supabase.co:5432/postgres": ("pa@ss:Top1/2#3?x", "db.abc.supabase.co"),
        "postgresql://postgres.abc:plain@aws-0-ap-northeast-1.pooler.supabase.com:5432/postgres": ("plain", "aws-0-ap-northeast-1.pooler.supabase.com"),
        "postgres://u:p%40already@h:5432/d": ("p@already", "h"),
        "'postgresql://u:p@h/d' ": ("p", "h"),
    }
    for raw, (password, host) in cases.items():
        monkeypatch.setenv("DATABASE_URL", raw)
        url = make_url(config.database_url())
        assert (url.drivername, url.password, url.host) == ("postgresql+psycopg", password, host), raw
        assert make_url(config.masked_database_url()).password == "****"  # never shown
    monkeypatch.delenv("DATABASE_URL")
    assert config.database_url().startswith("sqlite:///")


def test_initdb_says_what_is_wrong_without_the_password(monkeypatch, capsys):
    import sqlalchemy

    from paperagent import __main__ as cli

    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres:[s3cret@x]@db.example.invalid:5432/postgres")
    monkeypatch.setattr(cli.db, "init_db", mock.Mock(side_effect=sqlalchemy.exc.OperationalError(
        "connect", {}, Exception("failed to resolve host 'db.example.invalid'"))))
    with pytest.raises(SystemExit) as stop:
        cli.main(["initdb"])
    err = capsys.readouterr().err
    assert stop.value.code == 1 and "Cannot connect to the database" in err and "db.example.invalid" in err
    assert "s3cret" not in err and "****" in err


def test_supabase_url_is_the_project_address_whatever_was_pasted(monkeypatch):
    """A live review failed with 404 because SUPABASE_URL was the REST URL (.../rest/v1/)."""
    for raw in ("https://yqvk.supabase.co/rest/v1/", "https://yqvk.supabase.co", "yqvk.supabase.co",
                "https://yqvk.supabase.co/storage/v1", " 'https://yqvk.supabase.co/' "):
        assert config._supabase_url(raw) == "https://yqvk.supabase.co", raw
    assert config._supabase_url("") == ""
    monkeypatch.setattr(config, "SUPABASE_URL", config._supabase_url("https://yqvk.supabase.co/rest/v1/"))
    assert storage._sb_object("figures/188/fig1.png") == "https://yqvk.supabase.co/storage/v1/object/starwars/figures/188/fig1.png"


def test_supabase_errors_say_what_to_check(monkeypatch):
    monkeypatch.setattr(config, "STORAGE_BACKEND", "supabase")
    monkeypatch.setattr(config, "SUPABASE_URL", "https://yqvk.supabase.co")
    refused = mock.Mock(post=lambda *a, **k: mock.Mock(ok=False, status_code=403, text='{"message":"invalid signature"}'))
    monkeypatch.setattr(storage, "_sb", lambda: refused)
    with pytest.raises(storage.StorageError, match="service_role") as err:
        storage.put("figures/1/fig1.png", b"x", "image/png")
    assert "403" in str(err.value) and "invalid signature" in str(err.value)
