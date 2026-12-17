"""Editing card news by hand (admin only).

The rendered cards stay the starting point. An admin can replace any card
with an edited image: uploaded from the dashboard, imported from a Figma file
(frames named card_01, card_02, ... exported through the Figma REST API), or
sent by Claude Code through the token API. The first replacement keeps the
original next to it, so "원래 카드로 되돌리기" can bring it back.

Getting the cards into Figma: every render also stores figma.html, a static,
self-contained copy of the laid-out cards (one 1080x1350 element per card,
named card_NN). Claude Code with the Figma MCP server turns it into frames
(.claude/skills/card-news-figma).
"""
import io
import re
from datetime import datetime, timezone

from . import config, db, storage
from .collectors import http_get

CARD_SIZE = (1080, 1350)
_FRAME_NAME = re.compile(r"card[\s_-]*0*(\d{1,2})\b", re.I)
_FILE_KEY = re.compile(r"figma\.com/(?:design|file|proto|board)/([A-Za-z0-9]{10,})")
FIGMA_API = "https://api.figma.com/v1"


class EditError(ValueError):
    """Something the admin should be told (bad file, no token, no matching frames)."""


def get_item(kind: str, item_id: int):
    item = db.get_paper(item_id) if kind == "paper" else db.get_tech(item_id) if kind == "tech" else None
    if not item or not item.get("card_paths"):
        raise EditError("카드뉴스가 아직 없습니다.")
    return item


def prefix(kind: str, item_id: int) -> str:
    return f"cards/{item_id}/" if kind == "paper" else f"tech/{item_id}/cards/"


def edits(item) -> dict:
    return (item.get("review") or {}).get("_card_edits") or {}


def figma_html(kind: str, item_id: int):
    """The static HTML of the laid-out cards stored at render time, or None (cards made before this existed)."""
    got = storage.get(prefix(kind, item_id) + "figma.html")
    return got[0] if got else None


def _save(kind, item, review, videos):
    if kind == "paper":
        db.update_paper(item["id"], review=review, card_videos=videos)
    else:
        db.update_tech(item["id"], review=review, card_videos=videos)


def _png(data: bytes) -> bytes:
    """Any picture as a 1080x1350 PNG (scaled to fill and centre-cropped if the frame differs)."""
    from PIL import Image, ImageOps

    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as exc:
        raise EditError("이미지 파일이 아닙니다 (PNG나 JPG를 올려 주세요).") from exc
    im = im.convert("RGB")
    if im.size != CARD_SIZE:
        im = ImageOps.fit(im, CARD_SIZE, method=Image.LANCZOS)
    out = io.BytesIO()
    im.save(out, "PNG", optimize=True)
    return out.getvalue()


def replace(kind: str, item_id: int, images: dict, source: str, figma_url: str | None = None) -> list:
    """Replace cards {number: image bytes}. Returns the numbers replaced.
    A replaced video slide shows the edited still from then on."""
    item = get_item(kind, item_id)
    total = len(item["card_paths"])
    bad = [n for n in images if not 1 <= n <= total]
    if bad:
        raise EditError(f"카드 번호는 1~{total} 사이여야 합니다 ({', '.join(map(str, bad))}).")
    pre = prefix(kind, item_id)
    review = dict(item.get("review") or {})
    state = dict(review.get("_card_edits") or {})
    replaced = set(state.get("replaced") or [])
    videos = dict(item.get("card_videos") or {})
    removed = dict(state.get("videos_removed") or {})
    pngs = {n: _png(data) for n, data in images.items()}  # check every file before changing anything
    for n, png in sorted(pngs.items()):
        key = f"{pre}card_{n:02d}.png"
        backup = f"{pre}original/card_{n:02d}.png"
        if not storage.exists(backup):
            old = storage.get(key)
            if old:
                storage.put(backup, old[0], "image/png")
        storage.put(key, png, "image/png")
        replaced.add(n)
        if str(n) in videos:
            removed[str(n)] = videos.pop(str(n))
    state.update(replaced=sorted(replaced), videos_removed=removed, source=source,
                 at=datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S"))
    if figma_url:
        state["figma_url"] = figma_url
    review["_card_edits"] = state
    _save(kind, item, review, videos)
    return sorted(pngs)


def restore(kind: str, item_id: int) -> int:
    """Put the rendered cards (and their videos) back. Returns how many were restored."""
    item = get_item(kind, item_id)
    pre = prefix(kind, item_id)
    review = dict(item.get("review") or {})
    state = review.pop("_card_edits", None) or {}
    n_done = 0
    for n in state.get("replaced") or []:
        old = storage.get(f"{pre}original/card_{n:02d}.png")
        if old:
            storage.put(f"{pre}card_{n:02d}.png", old[0], "image/png")
            n_done += 1
    storage.delete_prefix(f"{pre}original/")
    videos = {**(item.get("card_videos") or {}), **(state.get("videos_removed") or {})}
    if state.get("figma_url"):  # keep the link to the Figma file
        review["_card_edits"] = {"figma_url": state["figma_url"]}
    _save(kind, item, review, videos)
    return n_done


def numbers_from_names(names, total: int) -> dict:
    """{index in names: card number} from file or frame names (card_03.png, Card 3, 03.png)."""
    out = {}
    for i, name in enumerate(names):
        m = _FRAME_NAME.search(name or "") or re.fullmatch(r"0*(\d{1,2})(?:\.\w+)?", (name or "").strip())
        if m and 1 <= int(m.group(1)) <= total:
            out[i] = int(m.group(1))
    return out


# --- Figma ------------------------------------------------------------------------

def figma_file_key(url: str) -> str:
    m = _FILE_KEY.search(url or "")
    if not m:
        raise EditError("Figma 파일 주소가 아닙니다. 예: https://www.figma.com/design/AbCd1234.../이름")
    return m.group(1)


def _figma_get(path, params=None):
    if not config.FIGMA_TOKEN:
        raise EditError("FIGMA_TOKEN이 설정되지 않았습니다. Figma 설정 → Security → Personal access tokens에서 "
                        "읽기 권한(file_content:read) 토큰을 만들어 환경 변수에 넣어 주세요.")
    try:
        return http_get(f"{FIGMA_API}{path}", params=params, retries=2, timeout=60,
                        headers={"X-Figma-Token": config.FIGMA_TOKEN}).json()
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (401, 403):
            raise EditError("Figma가 접근을 거절했습니다. 토큰과 파일 공유 권한을 확인해 주세요.") from exc
        if status == 404:
            raise EditError("Figma 파일을 찾을 수 없습니다. 주소를 확인해 주세요.") from exc
        raise


def _frames(node, depth=0):
    """Frames, components and groups on the pages, two levels deep at most."""
    for child in node.get("children") or []:
        if child.get("type") in ("FRAME", "COMPONENT", "INSTANCE", "GROUP", "SECTION"):
            yield child
            if depth < 1:
                yield from _frames(child, depth + 1)
        elif child.get("type") == "CANVAS":
            yield from _frames(child, depth)


def import_figma(kind: str, item_id: int, url: str) -> list:
    """Export the frames named card_NN from a Figma file and use them as the cards."""
    item = get_item(kind, item_id)
    total = len(item["card_paths"])
    key = figma_file_key(url)
    doc = _figma_get(f"/files/{key}", {"depth": 3}).get("document") or {}
    frames = list(_frames(doc))
    picked = {}
    for i, n in numbers_from_names([f.get("name") for f in frames], total).items():
        picked.setdefault(n, frames[i]["id"])
    if not picked:
        raise EditError("card_01, card_02 … 처럼 이름 붙은 프레임을 찾지 못했습니다. Figma에서 카드 프레임 이름을 확인해 주세요.")
    urls = _figma_get(f"/images/{key}", {"ids": ",".join(picked.values()), "format": "png", "scale": 1}).get("images") or {}
    images = {}
    for n, node_id in picked.items():
        if urls.get(node_id):
            images[n] = http_get(urls[node_id], retries=2, timeout=60).content
    if not images:
        raise EditError("Figma에서 이미지를 내보내지 못했습니다. 잠시 뒤 다시 시도해 주세요.")
    return replace(kind, item_id, images, source="figma", figma_url=url)
