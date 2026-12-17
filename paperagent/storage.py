"""Where card images, captions and extracted figures are kept.

Keys look like "cards/12/card_01.png" or "figures/12/fig3.png".
  * local - files under DATA_DIR (default for local runs)
  * db    - rows in the blobs table (default when DATABASE_URL is set, e.g. on
            Heroku, whose dyno filesystem is wiped on every restart)
  * supabase - a private Supabase Storage bucket (default when SUPABASE_URL and
            SUPABASE_SERVICE_ROLE_KEY are set; for Vercel, whose functions have
            no lasting disk and answer at most 4.5 MB - large files are served
            through short-lived signed links, see signed_url)
"""
import mimetypes
import shutil
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from . import config, db


def _local_path(key: str) -> Path:
    path = (config.DATA_DIR / key).resolve()
    if not str(path).startswith(str(config.DATA_DIR.resolve())):
        raise ValueError(f"bad storage key: {key}")
    return path


def _type(key: str) -> str:
    return mimetypes.guess_type(key)[0] or "application/octet-stream"


# --- Supabase Storage (REST) ----------------------------------------------------

_sb_session = None


def _sb():
    global _sb_session
    if _sb_session is None:
        import requests

        _sb_session = requests.Session()
        _sb_session.headers.update({"Authorization": f"Bearer {config.SUPABASE_SERVICE_ROLE_KEY}",
                                    "apikey": config.SUPABASE_SERVICE_ROLE_KEY})
    return _sb_session


def _sb_url(path: str) -> str:
    return f"{config.SUPABASE_URL}/storage/v1/{path}"


def _sb_object(key: str) -> str:
    return _sb_url(f"object/{config.SUPABASE_BUCKET}/{quote(key)}")


def _sb_ensure_bucket():
    r = _sb().post(_sb_url("bucket"), json={"id": config.SUPABASE_BUCKET, "name": config.SUPABASE_BUCKET, "public": False},
                   timeout=30)
    if r.status_code not in (200, 201, 400, 409):  # 400/409: it exists already
        r.raise_for_status()


def _sb_put(key, data, content_type):
    for attempt in range(2):
        r = _sb().post(_sb_object(key), data=data, timeout=120,
                       headers={"Content-Type": content_type, "x-upsert": "true", "cache-control": "no-cache"})
        if r.ok:
            return
        if attempt == 0 and r.status_code in (400, 404) and "bucket" in r.text.lower():
            _sb_ensure_bucket()  # first upload ever: make the private bucket
            continue
        _sb_fail(r, f"saving {key}")


class StorageError(RuntimeError):
    """Supabase Storage refused: the message says what to check."""


def _sb_fail(r, doing):
    hint = {401: "SUPABASE_SERVICE_ROLE_KEY가 맞는지 확인하세요 (anon 키가 아니라 service_role 키).",
            403: "SUPABASE_SERVICE_ROLE_KEY가 맞는지 확인하세요 (anon 키가 아니라 service_role 키).",
            404: f"SUPABASE_URL이 https://<프로젝트>.supabase.co 형태인지 확인하세요 (지금: {config.SUPABASE_URL})."}
    detail = (r.text or "")[:200].replace("\n", " ")
    raise StorageError(f"Supabase Storage {r.status_code} while {doing}: {detail} {hint.get(r.status_code, '')}".strip())


def _sb_get(key):
    r = _sb().get(_sb_object(key), timeout=120)
    if r.status_code in (400, 404):  # Supabase answers 400 "Object not found" too
        return None
    r.raise_for_status()
    return r.content, r.headers.get("Content-Type") or _type(key)


def _sb_list(prefix: str) -> list:
    """Every object key under prefix (folders are walked)."""
    folder = prefix.rstrip("/")
    keys, offset = [], 0
    while True:
        r = _sb().post(_sb_url(f"object/list/{config.SUPABASE_BUCKET}"), timeout=60,
                       json={"prefix": folder, "limit": 1000, "offset": offset, "sortBy": {"column": "name", "order": "asc"}})
        if r.status_code in (400, 404):
            return keys
        r.raise_for_status()
        rows = r.json() or []
        for row in rows:
            path = f"{folder}/{row['name']}" if folder else row["name"]
            if row.get("id") is None:  # a folder
                keys += _sb_list(path + "/")
            else:
                keys.append(path)
        if len(rows) < 1000:
            return keys
        offset += 1000


def _sb_delete(keys):
    for i in range(0, len(keys), 500):
        _sb().delete(_sb_url(f"object/{config.SUPABASE_BUCKET}"), json={"prefixes": keys[i:i + 500]}, timeout=60)


def signed_url(key: str, seconds: int = 3600):
    """A short-lived link straight to the file (Supabase only), or None."""
    if config.STORAGE_BACKEND != "supabase":
        return None
    r = _sb().post(_sb_url(f"object/sign/{config.SUPABASE_BUCKET}/{quote(key)}"), json={"expiresIn": seconds}, timeout=30)
    if not r.ok:
        return None
    link = (r.json() or {}).get("signedURL") or (r.json() or {}).get("signedUrl")
    return f"{config.SUPABASE_URL}/storage/v1{link}" if link and link.startswith("/") else link


def put(key: str, data: bytes, content_type: str | None = None):
    if config.STORAGE_BACKEND == "supabase":
        return _sb_put(key, data, content_type or _type(key))
    if config.STORAGE_BACKEND == "db":
        db.put_blob(key, data, content_type or _type(key))
    else:
        path = _local_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def put_file(key: str, path) -> str:
    put(key, Path(path).read_bytes())
    return key


def get(key: str):
    """Returns (bytes, content_type) or None."""
    if config.STORAGE_BACKEND == "supabase":
        return _sb_get(key)
    if config.STORAGE_BACKEND == "db":
        return db.get_blob(key)
    path = _local_path(key)
    if not path.is_file():
        return None
    return path.read_bytes(), _type(key)


def stored_at(key: str):
    """When an object was last written (UTC ISO), or None."""
    if config.STORAGE_BACKEND == "supabase":
        r = _sb().get(_sb_url(f"object/info/{config.SUPABASE_BUCKET}/{quote(key)}"), timeout=30)
        if not r.ok:
            return None
        info = r.json() or {}
        return info.get("updated_at") or info.get("last_modified") or info.get("created_at")
    if config.STORAGE_BACKEND == "db":
        return db.blob_updated_at(key)
    path = _local_path(key)
    if not path.is_file():
        return None
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).replace(microsecond=0).isoformat()


def exists(key: str) -> bool:
    if config.STORAGE_BACKEND == "supabase":
        return _sb().get(_sb_url(f"object/info/{config.SUPABASE_BUCKET}/{quote(key)}"), timeout=30).ok
    return get(key) is not None


def delete(key: str):
    if config.STORAGE_BACKEND == "supabase":
        return _sb_delete([key])
    if config.STORAGE_BACKEND == "db":
        db.delete_blobs(key, exact=True)
    else:
        _local_path(key).unlink(missing_ok=True)


def delete_prefix(prefix: str):
    if config.STORAGE_BACKEND == "supabase":
        return _sb_delete(_sb_list(prefix))
    if config.STORAGE_BACKEND == "db":
        db.delete_blobs(prefix)
    else:
        path = _local_path(prefix)
        if path.is_dir():
            shutil.rmtree(path)


def materialize(key: str, dest_dir: Path) -> Path | None:
    """Copy a stored object to a local file (e.g. so Chromium can load it)."""
    item = get(key)
    if item is None:
        return None
    dest = Path(dest_dir) / key.replace("/", "_")
    dest.write_bytes(item[0])
    return dest
