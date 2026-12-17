"""Talk to the STAR WARS dashboard's card API from Claude Code (card-news-figma skill).

    python scripts/starwars_cards.py check
    python scripts/starwars_cards.py info paper 161
    python scripts/starwars_cards.py html paper 161 /tmp/cards-paper-161.html
    python scripts/starwars_cards.py put  paper 161 3 card_03.png [--figma-url URL]
    python scripts/starwars_cards.py figma paper 161 /tmp/cards-paper-161.html
        (info + html in one call, cleaned for Figma's html_to_figma; prints a short JSON)

Where the dashboard and the token come from, first found wins:
  1. the environment: STARWARS_URL, STARWARS_ADMIN_TOKEN
  2. .claude/settings.local.json in this repository ("env": {...})
  3. .env in this repository (STARWARS_URL=..., STARWARS_ADMIN_TOKEN=...)
  4. for STARWARS_URL only: https://<app>.fly.dev from fly.toml
so nothing has to be exported before Claude Code starts. The token is never
printed. Standard library only.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KEYS = ("STARWARS_URL", "STARWARS_ADMIN_TOKEN")


def _from_dotenv(path: Path) -> dict:
    out = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        if key in KEYS:
            out[key] = value.strip().strip("'\"")
    return out


def _from_settings(path: Path) -> dict:
    try:
        env = json.loads(path.read_text(encoding="utf-8")).get("env") or {}
    except (OSError, ValueError):
        return {}
    return {k: str(env[k]) for k in KEYS if env.get(k)}


def _from_fly(path: Path) -> dict:
    try:
        m = re.search(r'^app\s*=\s*["\']([\w-]+)["\']', path.read_text(encoding="utf-8"), re.M)
    except OSError:
        return {}
    return {"STARWARS_URL": f"https://{m.group(1)}.fly.dev"} if m else {}


def settings(root: Path = ROOT) -> dict:
    """{STARWARS_URL, STARWARS_ADMIN_TOKEN, source} - from the environment, then the local files."""
    found, source = {}, {}
    for name, values in (("environment", {k: os.environ.get(k, "") for k in KEYS}),
                         (".claude/settings.local.json", _from_settings(root / ".claude" / "settings.local.json")),
                         (".env", _from_dotenv(root / ".env")),
                         ("fly.toml", _from_fly(root / "fly.toml"))):
        for k in KEYS:
            if not found.get(k) and values.get(k):
                found[k], source[k] = values[k], name
    found["STARWARS_URL"] = (found.get("STARWARS_URL") or "").rstrip("/")
    found["source"] = source
    return found


class ApiError(RuntimeError):
    pass


def _need(cfg):
    missing = [k for k in KEYS if not cfg.get(k)]
    if missing:
        raise ApiError(
            f"Missing {', '.join(missing)}. Add them to .env in this repository (git ignores it):\n"
            "  STARWARS_URL=https://<your-app>.fly.dev\n"
            "  STARWARS_ADMIN_TOKEN=<the same value as the server's ADMIN_API_TOKEN>\n"
            "No restart is needed: this script reads .env every time.")


def request(cfg, method: str, path: str, body: bytes | None = None, content_type: str | None = None):
    _need(cfg)
    req = urllib.request.Request(cfg["STARWARS_URL"] + path, data=body, method=method,
                                 headers={"Authorization": f"Bearer {cfg['STARWARS_ADMIN_TOKEN']}",
                                          "Accept": "application/json, text/html"})
    if content_type:
        req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        hint = {401: "the token was refused", 403: "the token was refused (check STARWARS_ADMIN_TOKEN = server's ADMIN_API_TOKEN, "
                     "and that ADMIN_API_TOKEN is set on the server)",
                404: "not found (wrong kind/id, or no Figma copy yet: press 카드 다시 만들기 on the post page)"}.get(exc.code, "")
        raise ApiError(f"{method} {path}: HTTP {exc.code} {hint}".strip()) from None
    except urllib.error.URLError as exc:
        raise ApiError(f"cannot reach {cfg['STARWARS_URL']}: {exc.reason}") from None


# --- figma.html -> HTML that html_to_figma converts cleanly --------------------------
# Figma has neither Pretendard nor the cards' "Mono" alias, and html_to_figma keeps
# elements the page hides and splits inline runs it cannot express as text ranges into
# separately placed layers, which overlap once Figma draws them in another font.

_STYLE = re.compile(r"(<style\b[^>]*>)(.*?)(</style>)", re.S | re.I)
_HIDDEN = re.compile(r"<([a-zA-Z][\w-]*)\b[^>]*?\shidden(?:=(?:\"[^\"]*\"|'[^']*'|[^\s>]*))?(?=[\s/>])[^>]*>")
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
FIGMA_FONTS = {"Pretendard": "Noto Sans KR", "Mono": "JetBrains Mono"}


def _drop_hidden(html: str) -> tuple[str, int]:
    """Remove every element carrying the hidden attribute, with its content."""
    count = 0
    while m := _HIDDEN.search(html):
        tag, end = m.group(1).lower(), m.end()
        if tag not in _VOID and not m.group(0).endswith("/>"):
            depth, tags = 1, re.compile(rf"<(/?){tag}\b[^>]*>", re.I)
            for t in tags.finditer(html, end):
                depth += -1 if t.group(1) else 1
                if depth == 0:
                    end = t.end()
                    break
            else:
                break  # unbalanced markup: leave the rest alone
        html, count = html[:m.start()] + html[end:], count + 1
    return html, count


def _figma_css(css: str) -> str:
    # Keep Pretendard's (and JetBrains Mono's) font data, so the page lays out as on the
    # dashboard, but under family names Figma has: the layers then come out editable.
    css = re.sub(r"@font-face\s*\{[^}]*font-weight:\s*600[^}]*\}", "", css)  # Noto Sans KR has no 600
    for old, new in FIGMA_FONTS.items():
        css = re.sub(rf"([\"']){old}\1", f'"{new}"', css)
    return re.sub(r"font-weight:\s*600\b", "font-weight: 700", css)


def figma_ready(html: str) -> tuple[str, dict]:
    """The dashboard's figma.html made ready for html_to_figma, and what was changed."""
    html, hidden = _drop_hidden(html)
    # word-by-word animation wrappers (<span class="m"><i>word</i></span>) -> plain words
    html, words = re.subn(r'<span class="m">\s*<([bi])\b[^>]*>(.*?)</\1>\s*</span>', r"\2", html, flags=re.S)
    # footnote marks raised with vertical-align become separate layers: keep them inline
    html, stars = re.subn(r'<sup class="star">(.*?)</sup>', r'<b style="color: var(--c); font-weight: 700">\1</b>',
                          html, flags=re.S)
    html = _STYLE.sub(lambda m: m.group(1) + _figma_css(m.group(2)) + m.group(3), html)
    cards = len(re.findall(r'<section\b[^>]*class="slide\b', html))
    return html, {"cards": cards, "hidden_removed": hidden, "words_merged": words, "marks_inlined": stars}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="starwars_cards")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    for name in ("info", "html", "put", "figma"):
        p = sub.add_parser(name)
        p.add_argument("kind", choices=["paper", "tech"])
        p.add_argument("id", type=int)
        if name in ("html", "figma"):
            p.add_argument("out")
        if name == "put":
            p.add_argument("n", type=int)
            p.add_argument("png")
            p.add_argument("--figma-url", default="")
    args = ap.parse_args(argv)
    cfg = settings()
    try:
        if args.cmd == "check":
            _need(cfg)
            status, _ = request(cfg, "GET", "/healthz")
            print(f"dashboard: {cfg['STARWARS_URL']} (from {cfg['source'].get('STARWARS_URL')}) - answers {status}")
            print(f"token: set (from {cfg['source'].get('STARWARS_ADMIN_TOKEN')}); it is checked by the first info/html call")
        elif args.cmd == "info":
            _, data = request(cfg, "GET", f"/api/admin/cards/{args.kind}/{args.id}")
            print(json.dumps(json.loads(data), ensure_ascii=False, indent=1))
        elif args.cmd == "html":
            _, data = request(cfg, "GET", f"/admin/cards/{args.kind}/{args.id}/figma.html")
            Path(args.out).write_bytes(data)
            print(f"saved {len(data):,} bytes to {args.out}")
        elif args.cmd == "figma":
            _, data = request(cfg, "GET", f"/api/admin/cards/{args.kind}/{args.id}")
            info = json.loads(data)
            if not info.get("figma_html"):
                raise ApiError("no Figma copy of these cards yet: press 카드 다시 만들기 on the post page, then retry")
            _, data = request(cfg, "GET", f"/admin/cards/{args.kind}/{args.id}/figma.html")
            html, changes = figma_ready(data.decode("utf-8"))
            Path(args.out).write_text(html, encoding="utf-8")
            print(json.dumps({"file_name": f"STAR WARS · {info.get('title') or f'{args.kind} {args.id}'}",
                              "cards": changes.pop("cards"), "html": args.out,
                              "previous_figma_url": (info.get("edits") or {}).get("figma_url"),
                              "cleaned": changes}, ensure_ascii=False))
        elif args.cmd == "put":
            from urllib.parse import quote

            png = Path(args.png).read_bytes()
            query = f"?figma_url={quote(args.figma_url, safe='')}" if args.figma_url else ""
            _, data = request(cfg, "PUT", f"/api/admin/cards/{args.kind}/{args.id}/{args.n}{query}", png,
                              "image/png" if args.png.lower().endswith(".png") else "image/jpeg")
            print(data.decode())
    except ApiError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
