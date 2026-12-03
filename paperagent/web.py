"""Dashboard routes."""
import hmac
import io
import re
import secrets
import logging
import threading
from datetime import date, datetime, timedelta, timezone
from functools import wraps

from flask import (Blueprint, abort, flash, jsonify, redirect, render_template, request, send_file, session,
                   url_for)

from . import agent, cardedit, cardnews, config, db, jobs, pdfs, pipeline, scheduler, skills, storage, technews
from .collectors import arxiv as arxiv_collector
from .collectors import short_error
from .collectors import tech as tech_sources
from .collectors import venues

log = logging.getLogger(__name__)

bp = Blueprint("web", __name__)

ARXIV_ID_RE = re.compile(r"(\d{4}\.\d{4,5})(v\d+)?")
ARXIV_CAT_RE = re.compile(r"^[a-z\-]+(\.[A-Za-z\-]+)?$")


# --- auth & csrf --------------------------------------------------------------

LOOPBACK = {"127.0.0.1", "::1"}


def is_admin():
    """Logged-in admin. Without ADMIN_PASSWORD only requests from this machine
    (127.0.0.1, local testing) count as admin; a public server such as Heroku,
    where requests arrive through a router, then has no admin until a password
    is set."""
    if config.ADMIN_PASSWORD:
        return session.get("admin") is True
    return request.remote_addr in LOOPBACK


def admin_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not is_admin():
            flash("관리자 로그인이 필요합니다.", "warn")
            return redirect(url_for("web.login", next=request.path))
        return fn(*a, **kw)

    return wrapper


def csrf_token():
    if "_csrf" not in session:
        session["_csrf"] = secrets.token_urlsafe(24)
    return session["_csrf"]


# What visitors may open: the lists and the finished write-ups, with the card
# images, clips and figures those pages show. Everything else (trends, queue,
# settings, runs, downloads, APIs, and any route added later) is for the admin.
PUBLIC_ENDPOINTS = {
    "web.index", "web.paper_detail", "web.tech_index", "web.tech_detail",
    "web.file_card", "web.file_card_video", "web.file_tech_card", "web.file_tech_video", "web.file_figure",
    "web.login", "web.logout", "web.healthz", "static",
}
# Claude Code (with the Figma MCP server) sends edited cards with the API token.
TOKEN_ENDPOINTS = {"web.api_card_edit_info", "web.api_card_put", "web.card_figma_html"}


def api_token_ok() -> bool:
    got = request.headers.get("Authorization", "")
    return bool(config.ADMIN_API_TOKEN) and got.startswith("Bearer ") and hmac.compare_digest(got[7:], config.ADMIN_API_TOKEN)


@bp.before_app_request
def visitors_see_write_ups_only():
    if request.endpoint in PUBLIC_ENDPOINTS or request.endpoint is None or is_admin():
        return None
    if request.endpoint in TOKEN_ENDPOINTS and api_token_ok():
        return None
    if request.path.startswith("/api/"):
        abort(403)
    flash("관리자 로그인이 필요합니다.", "warn")
    return redirect(url_for("web.login", next=request.path if request.method == "GET" else None))


@bp.before_app_request
def check_csrf():
    if request.method == "POST":
        token = request.form.get("_csrf") or request.headers.get("X-CSRF-Token")
        if not token or not hmac.compare_digest(token, session.get("_csrf", "")):
            abort(400, "CSRF token missing or invalid")


@bp.app_context_processor
def inject_globals():
    return {
        "site_name": config.SITE_NAME,
        "tagline": config.BRAND_TAGLINE,
        "csrf_token": csrf_token,
        "is_admin": is_admin(),
        "admin_enabled": bool(config.ADMIN_PASSWORD),
        "on_vercel": config.ON_VERCEL,
        "running": pipeline.is_running(),
        "api": agent.api_status(),
        "tech_tiles": cardnews.tech_tiles,
        "tech_maker": _tech_maker,
        "tech_source_names": {k: v["short"] for k, v in tech_sources.SOURCES.items()},
    }


def _tech_maker(t):
    """{name, mark} of the company behind a TECH post (mark: its official logo, or None)."""
    from . import logos

    made = logos.maker_for(t, t.get("review"))
    return {"name": made["name"], "mark": logos.svg(made["logo"], 15) if made["logo"] else None} if made else None


def _source_lookup():
    """Source label -> configured source id, for linking a paper's source to its filtered list."""
    out = {}
    for src in db.list_sources():
        out[src["name"]] = src["id"]
        if src["kind"] == "arxiv":
            out[f"arXiv · {src['value']}"] = src["id"]
    return out


@bp.app_context_processor
def inject_source_label():
    cache = {}

    def source_label(p):
        """[(label, source id or None)] for a paper: its journal/conference first, then where it was found."""
        if "lookup" not in cache:
            cache["lookup"] = _source_lookup()
        lookup = cache["lookup"]
        labels = []
        for name in (p.get("venue"), p.get("source_name")):
            if name and name not in [n for n, _ in labels]:
                labels.append((name, lookup.get(name) or (p.get("source_id") if name == p.get("source_name") else None)))
        return labels or [(p.get("source_kind") or "", None)]

    return {"source_label": source_label}


def _source_from_args():
    sid = request.args.get("source", type=int)
    return db.get_source(sid) if sid else None


def _source_nav(status_keys):
    """Configured sources with paper counts (for the given statuses), busiest first."""
    counts = db.source_counts()
    nav = []
    for src in db.list_sources():
        n = sum(counts.get(src["id"], {}).get(k, 0) for k in status_keys)
        label = src["name"].replace("arXiv · ", "") if src["kind"] == "arxiv" else src["name"]
        nav.append({"id": src["id"], "kind": src["kind"], "name": label, "count": n, "enabled": src["enabled"]})
    nav.sort(key=lambda x: (-x["count"], x["kind"] != "journal", x["name"].lower()))
    return nav


@bp.app_template_filter("dict_without")
def dict_without(d, *keys):
    return {k: v for k, v in (d or {}).items() if k not in keys}


@bp.app_template_filter("short_date")
def short_date(value):
    return (value or "")[:10]


@bp.app_template_filter("kst")
def to_local(value, fmt="%Y-%m-%d %H:%M"):
    """UTC ISO string or datetime -> display timezone (Asia/Seoul by default)."""
    if not value:
        return ""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(config.TIMEZONE).strftime(fmt)


@bp.route("/healthz")
def healthz():
    """For the host's health check (Fly.io): the app answers."""
    return "ok", 200, {"Content-Type": "text/plain"}


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if config.ADMIN_PASSWORD and hmac.compare_digest(request.form.get("password", ""), config.ADMIN_PASSWORD):
            session["admin"] = True
            nxt = request.args.get("next") or ""
            # only allow local paths as redirect targets
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("web.index"))
        flash("비밀번호가 올바르지 않습니다.", "error")
    return render_template("login.html")


@bp.route("/logout", methods=["POST"])
def logout():
    session.pop("admin", None)
    return redirect(url_for("web.index"))


# --- dashboard ----------------------------------------------------------------

@bp.route("/")
def index():
    keyword = request.args.get("keyword") or None
    sort = request.args.get("sort", "recent")
    search = request.args.get("q") or None
    days = request.args.get("days", type=int)
    page = max(request.args.get("page", 1, type=int), 1)
    source = _source_from_args()
    per_page = 24
    papers = db.query_papers(keyword=keyword, search=search, sort=sort, days=days, limit=per_page + 1,
                             offset=(page - 1) * per_page, source=source)
    has_more = len(papers) > per_page
    hf, _ = db.get_trending("hf_daily")
    surge, _ = db.get_trending("surge")
    return render_template(
        "index.html",
        papers=papers[:per_page],
        has_more=has_more,
        page=page,
        keywords=db.list_keywords(),
        keyword_counts=db.keyword_counts(),
        counts=db.paper_counts(),
        filters={"keyword": keyword, "sort": sort, "q": search or "", "days": days, "source": source},
        filter_args={k: v for k, v in {"keyword": keyword, "sort": sort, "q": search, "days": days,
                                       "source": source["id"] if source else None}.items() if v},
        source_nav=_source_nav(("done",)),
        hf=(hf or [])[:6],
        surge=(surge or [])[:5],
        tech_latest=db.query_tech(limit=4),
        runs=db.recent_runs(1),
        next_run=scheduler.next_run(),
    )


@bp.route("/paper/<int:paper_id>")
def paper_detail(paper_id):
    p = db.get_paper(paper_id)
    if not p or (p["status"] != "done" and not is_admin()):  # visitors see finished reviews only
        abort(404)
    caption = None
    if p["status"] == "done" and p.get("review"):
        caption = cardnews.build_caption(p, p["review"])
    figures = [f for f in (p.get("review") or {}).get("_figures", []) if f.get("key")]
    return render_template("paper.html", p=p, r=p.get("review") or {}, caption=caption, figures=figures,
                           share_url=request.url, slides=_slides("paper", p), rendering=_render_state(("paper", paper_id)),
                           editor=_card_editor("paper", p) if is_admin() and p.get("card_paths") else None)


def _slides(kind, item):
    """[{png, mp4, n}] for the card carousel (mp4 for the video slide)."""
    videos = item.get("card_videos") or {}
    version = cardedit.edits(item).get("at")  # edited cards get new URLs (the images are cached for a day)
    out = []
    for n in range(1, len(item.get("card_paths") or []) + 1):
        if kind == "paper":
            png = url_for("web.file_card", paper_id=item["id"], n=n)
            mp4 = url_for("web.file_card_video", paper_id=item["id"], n=n) if str(n) in videos else None
        else:
            png = url_for("web.file_tech_card", item_id=item["id"], n=n)
            mp4 = url_for("web.file_tech_video", item_id=item["id"], n=n) if str(n) in videos else None
        out.append({"n": n, "png": f"{png}?v={version}" if version else png, "mp4": mp4})
    return out


def _card_editor(kind, item):
    """What the admin's card-editing block needs."""
    pre = cardedit.prefix(kind, item["id"])
    return {"kind": kind, "id": item["id"], "edits": cardedit.edits(item),
            "has_figma_html": storage.exists(pre + "figma.html"), "figma_token": bool(config.FIGMA_TOKEN),
            "api_token": bool(config.ADMIN_API_TOKEN)}


# --- TECH posts -----------------------------------------------------------------

@bp.route("/tech")
def tech_index():
    source = request.args.get("source") if request.args.get("source") in tech_sources.SOURCES else None
    search = request.args.get("q") or None
    sort = request.args.get("sort") if request.args.get("sort") in ("recent", "interest") else "recent"
    days = request.args.get("days", type=int)
    page = max(request.args.get("page", 1, type=int), 1)
    per_page = 24
    items = db.query_tech(source=source, search=search, sort=sort, days=days, limit=per_page + 1, offset=(page - 1) * per_page)
    counts = db.tech_counts()
    settings = db.pipeline_settings()
    since_day = db.ago_iso(days=1)
    return render_template(
        "tech.html", items=items[:per_page], has_more=len(items) > per_page, page=page,
        filters={"source": source, "q": search or "", "sort": sort, "days": days},
        filter_args={k: v for k, v in {"source": source, "q": search, "sort": sort if sort != "recent" else None, "days": days}.items() if v},
        counts=counts, sources=tech_sources.SOURCES, settings=settings,
        today=sum(1 for t in db.query_tech(limit=200) if (t.get("reviewed_at") or "") >= since_day),
        upcoming=db.tech_next_targets(max(settings["tech_per_run"], 5))[:5],
        next_run=scheduler.next_run(),
    )


@bp.route("/tech/<int:item_id>")
def tech_detail(item_id):
    t = db.get_tech(item_id) or abort(404)
    if t["status"] != "done" and not is_admin():
        abort(404)
    r = t.get("review") or {}
    caption = technews.build_caption(t, r) if t["status"] == "done" and r.get("caption") else None
    return render_template("tech_item.html", t=t, r=r, caption=caption, slides=_slides("tech", t), share_url=request.url,
                           editor=_card_editor("tech", t) if is_admin() and t.get("card_paths") else None,
                           rendering=_render_state(("tech", item_id)),
                           tiles=cardnews.tech_tiles(t), source=tech_sources.SOURCES.get(t["source"], {}))


@bp.route("/tech/run", methods=["POST"])
@admin_required
def tech_run():
    ids = [i for i in request.form.getlist("item_id", type=int) if db.get_tech(i)]
    days = request.form.get("days", type=int)
    days = min(max(days, 1), 30) if days else None  # this run only; empty = the setting
    if not _api_ready_or_flash():
        return redirect(request.referrer or url_for("web.tech_index"))
    if _start("manual", tech_only=True, tech_ids=ids or None, tech_days=days):
        span = f"최근 {days}일" if days else f"최근 {db.pipeline_settings()['tech_lookback_days']}일"
        flash(f"선택한 {len(ids)}개로 테크 카드뉴스를 만드는 중입니다." if ids else
              f"{span} 테크 소식을 모아 카드뉴스를 만드는 중입니다. 오른쪽 위 진행 상황에서 볼 수 있어요.", "ok")
    else:
        flash("다른 실행이 진행 중입니다. 끝난 뒤 다시 눌러 주세요.", "warn")
    return redirect(request.referrer or url_for("web.tech_index"))


@bp.route("/tech/<int:item_id>/reprocess", methods=["POST"])
@admin_required
def tech_reprocess(item_id):
    """Read the item again from scratch (source, original, pictures, clips) and rewrite its post and cards."""
    if not db.get_tech(item_id):
        abort(404)
    if not _api_ready_or_flash():
        return redirect(url_for("web.tech_detail", item_id=item_id))
    if _start("manual", tech_only=True, tech_ids=[item_id]):
        flash("이 소식을 원문부터 다시 읽고 있습니다. 1~2분 뒤 새로고침해 주세요.", "ok")
    else:
        db.queue_tech([item_id])
        flash("다른 실행이 진행 중입니다. 대기열 맨 앞에 넣었습니다.", "warn")
    return redirect(url_for("web.tech_detail", item_id=item_id))


@bp.route("/tech/<int:item_id>/rerender", methods=["POST"])
@admin_required
def tech_rerender(item_id):
    if not db.get_tech(item_id):
        abort(404)
    started = _render_in_background(("tech", item_id), technews.rerender, item_id)
    flash("카드뉴스를 다시 만들고 있습니다. 30초~1분 뒤 자동으로 새로고침됩니다." if started else "이미 만드는 중입니다.", "ok")
    return redirect(url_for("web.tech_detail", item_id=item_id) + "#cards")


@bp.route("/files/tech/<int:item_id>/card/<int:n>")
def file_tech_card(item_id, n):
    return _send_stored(f"tech/{item_id}/cards/card_{n:02d}.png", f"tech{item_id}_card_{n:02d}.png",
                        as_attachment=request.args.get("dl") == "1")


@bp.route("/files/tech/<int:item_id>/card/<int:n>.mp4")
def file_tech_video(item_id, n):
    key = ((db.get_tech(item_id) or {}).get("card_videos") or {}).get(str(n)) or abort(404)
    return _send_stored(key, f"tech{item_id}_card_{n:02d}.mp4", as_attachment=request.args.get("dl") == "1")


@bp.route("/files/tech/<int:item_id>/cards.zip")
def file_tech_zip(item_id):
    t = db.get_tech(item_id)
    if not t or not t.get("card_paths"):
        abort(404)
    data = cardnews.zip_cards(f"tech/{item_id}/cards/", t["card_paths"], t.get("card_videos"))
    return _send_zip(data, f"technews-{cardnews.slug(t['title'])}.zip")


@bp.route("/trending")
def trending_view():
    panels = {}
    for kind in ("hf_daily", "active", "surge", "tracked"):
        panels[kind] = db.get_trending(kind)
    raw = db.keyword_activity(14)
    today = date.today()
    days = [(today - timedelta(days=i)).isoformat() for i in range(13, -1, -1)]
    activity = sorted(
        ({"kw": kw, "series": [(d, per_day.get(d, 0)) for d in days], "total": sum(per_day.values())}
         for kw, per_day in raw.items()),
        key=lambda a: a["total"], reverse=True,
    )
    peak = max((n for a in activity for _, n in a["series"]), default=1) or 1
    return render_template("trending.html", panels=panels, activity=activity, peak=peak)


@bp.route("/queue")
def queue():
    if request.args.get("kind") == "tech":
        return tech_queue()
    settings = db.pipeline_settings()
    threshold = settings["min_relevance"]
    db.apply_threshold(threshold)
    source = _source_from_args()
    lists = {s: db.papers_by_status(s, limit=300, order="relevance", source=source)
             for s in ("screened", "reading", "error", "skipped", "new")}

    # What will be read: the running run's list (with progress), else what the next run would pick.
    active = db.active_run()
    run = db.get_run(active["id"]) if active else None
    progress = (run or {}).get("progress") or {}
    if run and progress.get("targets"):
        plan = []
        for t in progress["targets"]:
            p = db.get_paper(t["id"]) or {"id": t["id"], "title": t["title"]}
            state = ("done" if t["id"] in progress.get("done", []) else "failed" if t["id"] in progress.get("failed", [])
                     else "now" if t["id"] == progress.get("current") else "wait")
            plan.append({**p, "state": state})
        plan_running = True
    else:
        plan = [{**p, "state": "next"} for p in pipeline.next_targets(settings)[0]]
        plan_running = False
    for i, p in enumerate(plan, start=1):
        p["order"] = i
    planned = {p["id"] for p in plan}
    if source:  # keep the reading order numbers, show only this source's papers
        mine = db.ids_from_source(source, planned)
        plan = [p for p in plan if p["id"] in mine]
    lists["screened"] = [p for p in lists["screened"] if p["id"] not in planned]
    lists["reading"] = [p for p in lists["reading"] if p["id"] not in planned]
    return render_template("queue.html", lists=lists, threshold=threshold, source=source, plan=plan,
                           plan_running=plan_running, run=run, max_reads=settings["max_full_reads"],
                           next_run=scheduler.next_run(), counts=_queue_counts(),
                           source_nav=_source_nav(("screened", "reading", "error", "skipped", "new")))


def _queue_counts():
    """Items waiting on each side, for the 논문 | 테크 switch."""
    papers = db.paper_counts()
    tech = db.tech_counts()["status"]
    return {"paper": sum(papers.get(k, 0) for k in ("screened", "reading", "new")),
            "tech": sum(tech.get(k, 0) for k in ("screened", "new"))}


def tech_queue():
    """The TECH side of the queue: what the next run will make, and everything waiting."""
    settings = db.pipeline_settings()
    source = request.args.get("source") if request.args.get("source") in tech_sources.SOURCES else None
    lists = {st: db.tech_by_status(st, limit=300, source=source) for st in ("screened", "error", "skipped", "new")}
    active = db.active_run()
    run = db.get_run(active["id"]) if active else None
    progress = (run or {}).get("progress") or {}
    if run and progress.get("tech_targets"):
        plan = []
        for t in progress["tech_targets"]:
            item = db.get_tech(t["id"]) or {"id": t["id"], "title": t["title"], "source": ""}
            state = ("done" if t["id"] in progress.get("tech_done", []) else "failed" if t["id"] in progress.get("tech_failed", [])
                     else "now" if t["id"] == progress.get("tech_current") else "wait")
            plan.append({**item, "state": state})
        plan_running = True
    else:
        plan = [{**t, "state": "next"} for t in db.tech_next_targets(settings["tech_per_run"])]
        plan_running = False
    for i, t in enumerate(plan, start=1):
        t["order"] = i
    planned = {t["id"] for t in plan}
    if source:
        plan = [t for t in plan if t.get("source") == source]
    lists["screened"] = [t for t in lists["screened"] if t["id"] not in planned]
    by_source = {}
    for st in ("screened", "error", "skipped", "new"):
        for t in db.tech_by_status(st, limit=1000):
            by_source[t["source"]] = by_source.get(t["source"], 0) + 1
    return render_template("queue_tech.html", lists=lists, plan=plan, plan_running=plan_running, run=run,
                           settings=settings, source=source, sources=tech_sources.SOURCES, by_source=by_source,
                           next_run=scheduler.next_run(), counts=_queue_counts())


@bp.route("/queue/tech", methods=["POST"])
@admin_required
def queue_tech_pick():
    """Make picked TECH items now, put them first for the next run, or set them aside."""
    ids = [int(i) for i in request.form.getlist("item_id") if i.isdigit()]
    back = url_for("web.queue", kind="tech")
    if not ids:
        flash("만들 소식을 하나 이상 선택해 주세요.", "warn")
        return redirect(back)
    when = request.form.get("when")
    if when == "skip":
        flash(f"{db.skip_tech(ids)}개를 만들지 않기로 했습니다. '흥미도 미달'에서 언제든 다시 고를 수 있어요.", "ok")
        return redirect(back)
    n = db.queue_tech(ids)
    if when == "now" and _api_ready_or_flash():
        if _start("manual", tech_only=True, tech_ids=ids):
            flash(f"선택한 {n}개로 테크 카드뉴스를 만들기 시작했습니다. 오른쪽 위에서 진행 상황을 볼 수 있어요.", "ok")
        else:
            flash(f"다른 실행이 진행 중이라 {n}개를 맨 앞에 넣었습니다. 다음 실행 때 가장 먼저 만듭니다.", "warn")
    else:
        flash(f"{n}개를 맨 앞에 넣었습니다. 다음 실행 때 가장 먼저 만듭니다.", "ok")
    return redirect(back)


def _api_ready_or_flash() -> bool:
    status = agent.api_status()
    if status.get("ok"):
        return True
    flash(f"Claude API를 쓸 수 없어 AI가 논문을 읽지 못합니다: {status.get('message')} "
          "API 키와 결제 상태를 확인한 뒤 설정 페이지에서 'API 다시 확인'을 눌러 주세요.", "error")
    return False


@bp.route("/queue/read", methods=["POST"])
@admin_required
def queue_read():
    """Hand-pick papers (including ones under the relevance threshold) for the AI to read."""
    ids = [int(i) for i in request.form.getlist("paper_id") if i.isdigit()]
    if not ids:
        flash("읽힐 논문을 하나 이상 선택해 주세요.", "warn")
        return redirect(url_for("web.queue"))
    if request.form.get("when") == "skip":
        n = db.skip_papers(ids)
        flash(f"{n}편을 읽지 않기로 했습니다. '관련도 미달'에서 언제든 다시 고를 수 있어요.", "ok")
        return redirect(url_for("web.queue"))
    n = db.queue_papers(ids)
    if request.form.get("when") == "now" and _api_ready_or_flash():
        if _start("manual", paper_ids=ids):
            flash(f"선택한 {n}편을 지금 읽기 시작했습니다. 몇 분 뒤 새로고침해 주세요.", "ok")
        else:
            flash(f"다른 실행이 진행 중이라 {n}편을 대기열 맨 앞에 넣었습니다. 다음 실행 때 가장 먼저 읽습니다.", "warn")
    else:
        flash(f"{n}편을 대기열 맨 앞에 넣었습니다. 다음 실행 때 가장 먼저 읽습니다.", "ok")
    return redirect(url_for("web.queue"))


# --- files --------------------------------------------------------------------

def _signed_redirect(key, download_name=None, as_attachment=False):
    """Supabase: send big files (videos, ZIPs) straight from storage - a Vercel
    function cannot answer with more than 4.5 MB."""
    link = storage.signed_url(key)
    if not link:
        return None
    if as_attachment and download_name:
        from urllib.parse import quote

        link += ("&" if "?" in link else "?") + "download=" + quote(download_name)
    return redirect(link)


def _send_zip(data: bytes, name: str):
    if config.STORAGE_BACKEND == "supabase":
        key = f"exports/{name}"
        storage.put(key, data, "application/zip")
        resp = _signed_redirect(key, name, as_attachment=True)
        if resp:
            return resp
    return send_file(io.BytesIO(data), mimetype="application/zip", as_attachment=True, download_name=name)


def _send_stored(key: str, download_name=None, as_attachment=False):
    if config.STORAGE_BACKEND == "supabase" and key.endswith((".mp4", ".zip")):
        resp = _signed_redirect(key, download_name or key.rsplit("/", 1)[-1], as_attachment)
        if resp:
            return resp
    item = storage.get(key)
    if item is None:
        abort(404)
    data, content_type = item
    resp = send_file(io.BytesIO(data), mimetype=content_type, download_name=download_name or key.rsplit("/", 1)[-1],
                     as_attachment=as_attachment, max_age=86400)
    return resp


@bp.route("/files/card/<int:paper_id>/<int:n>")
def file_card(paper_id, n):
    return _send_stored(f"cards/{paper_id}/card_{n:02d}.png", f"paper{paper_id}_card_{n:02d}.png",
                        as_attachment=request.args.get("dl") == "1")


@bp.route("/files/card/<int:paper_id>/<int:n>.mp4")
def file_card_video(paper_id, n):
    p = db.get_paper(paper_id)
    key = ((p or {}).get("card_videos") or {}).get(str(n))
    if not key:
        abort(404)
    return _send_stored(key, f"paper{paper_id}_card_{n:02d}.mp4", as_attachment=request.args.get("dl") == "1")


@bp.route("/files/cards/<int:paper_id>.zip")
def file_cards_zip(paper_id):
    p = db.get_paper(paper_id)
    if not p or not p.get("card_paths"):
        abort(404)
    data = cardnews.zip_cards(f"cards/{paper_id}/", p["card_paths"], p.get("card_videos"))
    return _send_zip(data, f"cardnews-{cardnews.slug(p['title'])}.zip")


# --- card editing (admin) ----------------------------------------------------------

def _card_back(kind, item_id):
    return redirect((url_for("web.paper_detail", paper_id=item_id) if kind == "paper"
                     else url_for("web.tech_detail", item_id=item_id)) + "#cards")


def _kind_or_404(kind):
    if kind not in ("paper", "tech"):
        abort(404)


@bp.route("/admin/cards/<kind>/<int:item_id>/figma.html")
def card_figma_html(kind, item_id):
    """The laid-out cards as one static HTML file, for the Figma MCP server (html_to_figma)."""
    _kind_or_404(kind)
    data = cardedit.figma_html(kind, item_id)
    if data is None:
        abort(404, "No Figma copy of these cards yet: make the cards again once.")
    return send_file(io.BytesIO(data), mimetype="text/html", as_attachment=request.args.get("dl") == "1",
                     download_name=f"{kind}{item_id}-cards-figma.html", max_age=0)


@bp.route("/admin/cards/<kind>/<int:item_id>/upload", methods=["POST"])
@admin_required
def card_upload(kind, item_id):
    """Edited card images from the dashboard: file names give the card numbers (card_03.png), or one file and a number."""
    _kind_or_404(kind)
    files = [f for f in request.files.getlist("images") if f and f.filename]
    try:
        if not files:
            raise cardedit.EditError("올릴 이미지를 골라 주세요.")
        total = len(cardedit.get_item(kind, item_id)["card_paths"])
        number = request.form.get("number", type=int)
        if number and len(files) == 1:
            images = {number: files[0].read()}
        else:
            found = cardedit.numbers_from_names([f.filename for f in files], total)
            if len(found) != len(files):
                raise cardedit.EditError("파일 이름에 카드 번호를 넣어 주세요 (예: card_03.png). 한 장만 올릴 때는 번호를 고를 수 있어요.")
            images = {found[i]: f.read() for i, f in enumerate(files)}
        done = cardedit.replace(kind, item_id, images, source="upload")
        flash(f"카드 {', '.join(map(str, done))}번을 올린 이미지로 바꿨습니다.", "ok")
    except cardedit.EditError as exc:
        flash(str(exc), "error")
    return _card_back(kind, item_id)


@bp.route("/admin/cards/<kind>/<int:item_id>/figma-import", methods=["POST"])
@admin_required
def card_figma_import(kind, item_id):
    _kind_or_404(kind)
    try:
        done = cardedit.import_figma(kind, item_id, request.form.get("figma_url", "").strip())
        flash(f"Figma에서 카드 {', '.join(map(str, done))}번을 가져왔습니다.", "ok")
    except cardedit.EditError as exc:
        flash(str(exc), "error")
    except Exception as exc:
        log.warning("Figma import failed: %s", exc)
        flash(f"Figma에서 가져오지 못했습니다: {short_error(exc)}", "error")
    return _card_back(kind, item_id)


@bp.route("/admin/cards/<kind>/<int:item_id>/restore", methods=["POST"])
@admin_required
def card_restore(kind, item_id):
    _kind_or_404(kind)
    try:
        n = cardedit.restore(kind, item_id)
        flash(f"카드 {n}장을 원래대로 되돌렸습니다.", "ok")
    except cardedit.EditError as exc:
        flash(str(exc), "error")
    return _card_back(kind, item_id)


@bp.route("/api/admin/cards/<kind>/<int:item_id>")
def api_card_edit_info(kind, item_id):
    """For Claude Code: the post, its card count and where to get the Figma HTML."""
    _kind_or_404(kind)
    try:
        item = cardedit.get_item(kind, item_id)
    except cardedit.EditError as exc:
        return jsonify({"error": str(exc)}), 404
    title = (item.get("review") or {}).get("title_ko") or item.get("title")
    return jsonify({"kind": kind, "id": item_id, "title": title, "cards": len(item["card_paths"]),
                    "figma_html": url_for("web.card_figma_html", kind=kind, item_id=item_id, _external=True)
                    if cardedit.figma_html(kind, item_id) is not None else None,
                    "card_size": list(cardedit.CARD_SIZE), "edits": cardedit.edits(item)})


@bp.route("/api/admin/cards/<kind>/<int:item_id>/<int:n>", methods=["PUT"])
def api_card_put(kind, item_id, n):
    """For Claude Code: replace card n with the PNG/JPG in the request body (?figma_url= to remember the file)."""
    _kind_or_404(kind)
    try:
        done = cardedit.replace(kind, item_id, {n: request.get_data()}, source="api",
                                figma_url=request.args.get("figma_url") or None)
    except cardedit.EditError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"replaced": done})


@bp.route("/files/figure/<int:paper_id>/<name>")
def file_figure(paper_id, name):
    if not re.fullmatch(r"(fig\d+|page1)\.png", name):
        abort(404)
    return _send_stored(f"figures/{paper_id}/{name}")


# --- settings & admin actions -------------------------------------------------

@bp.route("/settings")
@admin_required
def settings():
    candidates = session.pop("journal_candidates", None)
    return render_template(
        "settings.html",
        keywords=db.list_keywords(),
        sources=[{**src, "meta": pipeline.venue_meta(src) if src["kind"] == "journal" else {}} for src in db.list_sources()],
        source_counts=db.source_counts(),
        arxiv_categories=arxiv_collector.CATEGORY_NAMES,
        type_label=venues.TYPE_LABEL,
        tech_source_list=tech_sources.SOURCES,
        tech_counts=db.tech_counts(),
        reading_skills=skills.active(),
        worker={"remote": jobs.remote(), "dispatch": bool(config.GITHUB_DISPATCH_TOKEN), "repo": config.GITHUB_REPO,
                "workflow": config.WORKER_WORKFLOW, "jobs": db.recent_jobs(8) if jobs.remote() else []},
        settings=db.pipeline_settings(),
        runs=db.recent_runs(8),
        next_run=scheduler.next_run(),
        candidates=candidates,
        models={"screen": config.SCREEN_MODEL, "read": config.READER_MODEL,
                "judge": config.JUDGE_MODEL, "write": config.WRITER_MODEL},
        cost=db.cost_summary(30),
        on_heroku=config.ON_HEROKU,
        scheduler_enabled=config.SCHEDULER_ENABLED,
        timezone_name=str(config.TIMEZONE),
    )


@bp.route("/settings/api-check", methods=["POST"])
@admin_required
def api_check():
    status = agent.check_api()
    if status.get("ok"):
        flash("Claude API가 정상입니다. 다음 실행부터 AI가 다시 논문을 읽습니다.", "ok")
    else:
        flash(f"Claude API를 쓸 수 없습니다: {status.get('message')}", "error")
    return redirect(request.referrer or url_for("web.settings"))


@bp.route("/trending/refresh", methods=["POST"])
@admin_required
def trending_refresh():
    """Refresh the trend panels (no Claude API needed)."""
    if pipeline.is_running():
        flash("다른 실행이 진행 중입니다. 끝나면 트렌드도 함께 갱신됩니다.", "warn")
    else:
        if jobs.remote():
            jobs.request("trending")
        else:
            threading.Thread(target=pipeline.refresh_trending_only, daemon=True).start()
        flash("트렌드를 갱신하고 있습니다. 1~2분 뒤 새로고침해 주세요.", "ok")
    return redirect(url_for("web.trending_view"))


@bp.route("/settings/keywords", methods=["POST"])
@admin_required
def add_keyword():
    added = 0
    for term in re.split(r"[,\n]", request.form.get("term", "")):
        added += db.add_keyword(term[:80])
    flash(f"키워드 {added}개를 추가했습니다." if added else "추가된 키워드가 없습니다 (중복이거나 빈 값).",
          "ok" if added else "warn")
    return redirect(url_for("web.settings") + "#keywords")


@bp.route("/settings/keywords/<int:kid>/delete", methods=["POST"])
@admin_required
def delete_keyword(kid):
    db.delete_keyword(kid)
    flash("키워드를 삭제했습니다.", "ok")
    return redirect(url_for("web.settings") + "#keywords")


@bp.route("/settings/sources/arxiv", methods=["POST"])
@admin_required
def add_arxiv_source():
    # the field suggests "cs.RO  Robotics"; keep just the code
    cat = (request.form.get("category", "").split() or [""])[0]
    if not ARXIV_CAT_RE.match(cat):
        flash("arXiv 분야 코드 형식이 아닙니다 (예: cs.RO, stat.ML).", "error")
    elif db.add_source("arxiv", cat, f"arXiv · {arxiv_collector.CATEGORY_NAMES.get(cat, cat)}"):
        flash(f"arXiv {cat} 분야를 추가했습니다. 다음 실행부터 이 분야의 새 논문을 모읍니다.", "ok")
    else:
        flash("이미 등록된 분야입니다.", "warn")
    return redirect(url_for("web.settings") + "#sources")


@bp.route("/settings/sources/journal/search", methods=["POST"])
@admin_required
def search_journal():
    name = request.form.get("name", "").strip()[:200]
    if name:
        results, error = venues.search(name)
        session["journal_candidates"] = {"query": name, "results": results, "error": bool(error)}
    return redirect(url_for("web.settings") + "#sources")


def _same_name(name):
    return next((s for s in db.list_sources(kind="journal") if s["name"].lower() == name.lower()), None)


@bp.route("/settings/sources/journal", methods=["POST"])
@admin_required
def add_journal():
    """Add a journal/conference: a well-known venue (key), an OpenAlex source (id),
    or just a name to look up on the next run."""
    f = request.form
    key, oa_id, name = f.get("key", "").strip(), f.get("id", "").strip(), f.get("name", "").strip()[:200]
    known = venues.KNOWN.get(key) or (venues.find_known(name) if name else None)
    if oa_id and not re.fullmatch(r"S\d+", oa_id):
        flash("잘못된 저널 선택입니다.", "error")
        return redirect(url_for("web.settings") + "#sources")
    if known and not oa_id:
        name, value = known["short"], f"venue:{known['key']}"
        meta = {"type": known["type"], "full": known["full"], "arxiv_terms": known["arxiv_terms"]}
    elif oa_id:
        vtype = f.get("type") or "journal"
        meta = {"type": "conference" if vtype == "conference" else "journal", "full": name, "openalex_id": oa_id,
                "arxiv_terms": known["arxiv_terms"] if known else []}
        if known:
            name = known["short"]
        value = oa_id
    elif name:
        value, meta = f"name:{name}", None
    else:
        return redirect(url_for("web.settings") + "#sources")
    existing = _same_name(name)
    if existing:
        flash(f"'{name}'은(는) 이미 등록되어 있습니다.", "warn")
    elif db.add_source("journal", value, name, meta):
        label = venues.TYPE_LABEL.get((meta or {}).get("type"), "저널·학회")
        how = []
        if (meta or {}).get("arxiv_terms"):
            how.append("arXiv에 올라온 논문 중 이 이름이 적힌 것")
        if (meta or {}).get("openalex_id") or (known and not oa_id):
            how.append("OpenAlex 목록")
        detail = f" ({' + '.join(how)}에서 모읍니다)" if how else " (다음 실행 때 OpenAlex에서 찾아 연결합니다)"
        flash(f"{label} '{name}'을(를) 추가했습니다{detail}.", "ok")
        session.pop("journal_candidates", None)
    else:
        flash("이미 등록된 저널입니다.", "warn")
    return redirect(url_for("web.settings") + "#sources")


@bp.route("/settings/sources/<int:sid>/toggle", methods=["POST"])
@admin_required
def toggle_source(sid):
    src = next((s for s in db.list_sources() if s["id"] == sid), None)
    if src:
        db.update_source(sid, enabled=0 if src["enabled"] else 1)
    return redirect(url_for("web.settings") + "#sources")


@bp.route("/settings/sources/<int:sid>/delete", methods=["POST"])
@admin_required
def delete_source(sid):
    db.delete_source(sid)
    flash("소스를 삭제했습니다.", "ok")
    return redirect(url_for("web.settings") + "#sources")


@bp.route("/settings/pipeline", methods=["POST"])
@admin_required
def save_pipeline():
    f = request.form
    try:
        values = {
            "interval_hours": min(max(int(f["interval_hours"]), 1), 168),
            "lookback_days": min(max(int(f["lookback_days"]), 1), 30),
            "max_per_source": min(max(int(f["max_per_source"]), 5), 200),
            "max_full_reads": min(max(int(f["max_full_reads"]), 0), 50),
            "min_relevance": min(max(float(f["min_relevance"]), 0.0), 10.0),
        }
    except (KeyError, ValueError):
        flash("숫자를 확인해 주세요.", "error")
        return redirect(url_for("web.settings") + "#pipeline")
    for k, v in values.items():
        db.set_setting(k, v)
    db.apply_threshold(values["min_relevance"])
    flash("파이프라인 설정을 저장했습니다.", "ok")
    return redirect(url_for("web.settings") + "#pipeline")


@bp.route("/settings/tech", methods=["POST"])
@admin_required
def save_tech_settings():
    f = request.form
    try:
        per_run = min(max(int(f["tech_per_run"]), 0), 10)
        min_interest = min(max(float(f["tech_min_interest"]), 0.0), 10.0)
        lookback = min(max(int(f.get("tech_lookback_days") or 1), 1), 30)
        per_source = min(max(int(f.get("tech_max_per_source") or 15), 5), 100)
    except (KeyError, ValueError):
        flash("숫자를 확인해 주세요.", "error")
        return redirect(url_for("web.settings") + "#tech")
    db.set_setting("tech_per_run", per_run)
    db.set_setting("tech_min_interest", min_interest)
    db.set_setting("tech_lookback_days", lookback)
    db.set_setting("tech_max_per_source", per_source)
    db.set_setting("tech_sources", [k for k in tech_sources.SOURCES if f.get(f"src_{k}")])
    flash("테크 소식 설정을 저장했습니다." + (" 실행마다 만드는 수가 0이라 정기 실행에서는 만들지 않습니다." if per_run == 0 else ""), "ok")
    return redirect(url_for("web.settings") + "#tech")


@bp.route("/run", methods=["POST"])
@admin_required
def run_now():
    api_ok = agent.api_status().get("ok")
    if _start("manual"):
        if api_ok:
            flash("실행을 시작했습니다. 오른쪽 위 '논문 읽는 중'을 누르면 진행 상황을 볼 수 있어요.", "ok")
        else:
            flash("Claude API에 문제가 있어 논문 수집과 트렌드 갱신만 진행합니다. API 키와 결제 상태를 확인해 주세요.", "warn")
    else:
        flash("이미 실행 중입니다.", "warn")
    return redirect(request.referrer or url_for("web.index"))


@bp.route("/run/stop", methods=["POST"])
@admin_required
def run_stop():
    stopped = pipeline.stop(request.form.get("run_id", type=int))
    if request.accept_mimetypes.best == "application/json":
        return jsonify(stopped=stopped)
    flash("실행을 강제 종료했습니다. 읽던 논문은 대기열로 돌아갔습니다." if stopped else "실행 중인 작업이 없습니다.",
          "ok" if stopped else "warn")
    return redirect(request.referrer or url_for("web.queue"))


@bp.route("/papers/add", methods=["POST"])
@admin_required
def add_paper():
    m = ARXIV_ID_RE.search(request.form.get("arxiv", ""))
    if not m:
        flash("arXiv 링크나 ID를 입력해 주세요 (예: 2410.01234).", "error")
        return redirect(request.referrer or url_for("web.settings"))
    try:
        pid = pipeline.add_arxiv_paper(m.group(1))
    except Exception as exc:
        flash(f"논문을 가져오지 못했습니다: {exc}", "error")
        return redirect(request.referrer or url_for("web.settings"))
    if not _api_ready_or_flash():
        return redirect(url_for("web.paper_detail", paper_id=pid))
    if _start("manual", paper_ids=[pid]):
        flash("논문을 읽기 시작했습니다. 몇 분 뒤 새로고침해 주세요.", "ok")
    else:
        flash("다른 실행이 진행 중입니다. 논문은 대기열에 추가되어 다음 실행 때 읽습니다.", "warn")
    return redirect(url_for("web.paper_detail", paper_id=pid))


@bp.route("/settings/upload", methods=["POST"])
@admin_required
def upload_pdf():
    """PDFs uploaded by the admin: rated, read in full, reviewed and turned into card news."""
    files = [f for f in request.files.getlist("pdf") if f and f.filename]
    if not files:
        flash("올릴 PDF 파일을 골라 주세요.", "warn")
        return redirect(url_for("web.settings") + "#upload")
    title = request.form.get("title", "").strip() if len(files) == 1 else ""
    added, errors = [], []
    for f in files:
        try:
            pid, new = pipeline.add_uploaded_pdf(f.read(), f.filename, title)
            added.append(pid)
            if not new:
                db.queue_papers([pid])
        except ValueError as exc:
            errors.append(str(exc))
    for e in errors:
        flash(e, "error")
    if not added:
        return redirect(url_for("web.settings") + "#upload")
    if not _api_ready_or_flash():
        flash(f"{len(added)}편을 대기열 맨 앞에 넣었습니다. API를 확인하면 다음 실행 때 읽습니다.", "warn")
    elif _start("manual", paper_ids=added):
        flash(f"{len(added)}편을 올렸습니다. 관련도 판단 → 정독 → 평가 → 카드뉴스 순서로 진행합니다. "
              "오른쪽 위 '논문 읽는 중'을 누르면 진행 상황을 볼 수 있어요.", "ok")
    else:
        flash(f"다른 실행이 진행 중이라 {len(added)}편을 대기열 맨 앞에 넣었습니다. 다음 실행 때 가장 먼저 읽습니다.", "warn")
    return redirect(url_for("web.paper_detail", paper_id=added[0]) if len(added) == 1 else url_for("web.queue"))


@bp.route("/files/upload/<int:paper_id>.pdf")
@admin_required
def file_upload(paper_id):
    """An uploaded PDF, while it is still kept (until its review succeeds)."""
    p = db.get_paper(paper_id)
    if not p or not (p.get("pdf_url") or "").startswith("storage:"):
        abort(404)
    return _send_stored(p["pdf_url"][len("storage:"):], download_name=pdfs.safe_filename(p["title"]))


@bp.app_errorhandler(413)
def too_large(_):
    flash("파일이 너무 큽니다. 한 번에 200MB, 파일당 60MB까지 올릴 수 있어요.", "error")
    return redirect(url_for("web.settings") + "#upload")


@bp.route("/paper/<int:paper_id>/reprocess", methods=["POST"])
@admin_required
def reprocess(paper_id):
    if not db.get_paper(paper_id):
        abort(404)
    if not _api_ready_or_flash():
        return redirect(request.referrer or url_for("web.paper_detail", paper_id=paper_id))
    if _start("manual", paper_ids=[paper_id]):
        flash("AI가 이 논문을 읽기 시작했습니다. 몇 분 뒤 새로고침해 주세요.", "ok")
    else:
        db.queue_papers([paper_id])
        flash("다른 실행이 진행 중입니다. 대기열 맨 앞에 넣었습니다.", "warn")
    return redirect(url_for("web.paper_detail", paper_id=paper_id))


# Card rendering (10 slides plus the closing video) can take longer than the
# 30 seconds Heroku's router waits for a response, so it runs in the background;
# the page shows that it is being made and reloads itself.
_rendering = set()
_render_errors = {}
_render_lock = threading.Lock()


def _start(*args, **kwargs) -> bool:
    """Start a run here, or queue it for the worker (remote mode) and say so."""
    started = pipeline.run_in_background(*args, **kwargs)
    if started and jobs.remote():
        flash("작업 서버에 요청했습니다. 작업 서버가 다음에 돌 때 처리하고, 진행 상황은 실행 콘솔에서 볼 수 있어요.", "ok")
    return started


def _render_in_background(key, fn, item_id) -> bool:
    if jobs.remote():  # the worker makes the cards
        if jobs.pending("rerender", kind=key[0], id=item_id):
            return False
        jobs.request("rerender", kind=key[0], id=item_id)
        return True
    with _render_lock:
        if key in _rendering:
            return False
        _rendering.add(key)
        _render_errors.pop(key, None)

    def work():
        try:
            fn(item_id)
        except Exception as exc:  # shown on the page next time
            _render_errors[key] = str(exc)[:300]
        finally:
            _rendering.discard(key)

    threading.Thread(target=work, daemon=True).start()
    return True


def _render_state(key):
    """(being made now?, last error) for a post's cards; the error is shown once."""
    if jobs.remote():
        busy = jobs.pending("rerender", kind=key[0], id=key[1])
        err = None if busy else jobs.failed("rerender", kind=key[0], id=key[1])
        if err and session.get("render_error_shown") != f"{key}:{err[:40]}":
            session["render_error_shown"] = f"{key}:{err[:40]}"
            flash(f"카드뉴스 생성 실패: {err[:300]}", "error")
        return busy
    err = _render_errors.pop(key, None)
    if err:
        flash(f"카드뉴스 생성 실패: {err}", "error")
    return key in _rendering


@bp.route("/paper/<int:paper_id>/rerender", methods=["POST"])
@admin_required
def rerender(paper_id):
    if not db.get_paper(paper_id):
        abort(404)
    started = _render_in_background(("paper", paper_id), pipeline.rerender_cards, paper_id)
    flash("카드뉴스를 다시 만들고 있습니다. 30초~1분 뒤 자동으로 새로고침됩니다." if started else "이미 만드는 중입니다.", "ok")
    return redirect(url_for("web.paper_detail", paper_id=paper_id) + "#cards")


# --- JSON API -----------------------------------------------------------------

def _run_summary(run, with_log):
    started = datetime.fromisoformat(run["started_at"])
    ended = datetime.fromisoformat(run["finished_at"]) if run.get("finished_at") else datetime.now(timezone.utc)
    out = {k: run.get(k) for k in ("id", "status", "trigger", "started_at", "finished_at")}
    out.update(elapsed_s=int((ended - started).total_seconds()), progress=run.get("progress") or {},
               stats={k: run["stats"].get(k) for k in ("new", "screened_in", "reviewed", "failed", "cost_usd") if k in run["stats"]},
               started_label=to_local(run["started_at"], "%m.%d %H:%M"))
    if with_log:
        out["log"] = (run.get("log") or "").splitlines()[-400:]
    return out


@bp.route("/api/status")
def api_status():
    nr = scheduler.next_run()
    api = agent.api_status()
    last = (db.recent_runs(1) or [None])[0]
    return jsonify(running=pipeline.is_running(), next_run=nr.isoformat() if nr else None,
                   counts=db.paper_counts(), last_run=_run_summary(last, is_admin()) if last else None,
                   api={"ok": bool(api.get("ok")), "message": api.get("message")})


@bp.route("/api/run/live")
def run_live():
    """What the console drawer shows: the active run, else the last one."""
    active = db.active_run()
    run = db.get_run(active["id"]) if active else None
    if not run:
        last = (db.recent_runs(1) or [None])[0]
        run = db.get_run(last["id"]) if last else None
    return jsonify(running=bool(active), admin=is_admin(), run=_run_summary(run, is_admin()) if run else None)


@bp.route("/api/papers")
def api_papers():
    papers = db.query_papers(sort=request.args.get("sort", "recent"), limit=min(request.args.get("limit", 50, type=int), 200))
    out = []
    for p in papers:
        r = p.get("review") or {}
        out.append({
            "id": p["id"], "title": p["title"], "title_ko": r.get("title_ko"), "url": p["url"],
            "pdf_url": p.get("pdf_url"), "published": p.get("published"),
            "scores": {"methodology": p["score_method"], "novelty": p["score_novelty"], "overall": p["score_overall"]},
            "one_liner": r.get("one_liner"), "tldr": r.get("tldr"), "tags": r.get("tags", []),
            "detail": url_for("web.paper_detail", paper_id=p["id"], _external=True),
        })
    return jsonify(out)
