"""Runtime configuration, read from environment variables (and an optional .env file)."""
import os
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv is optional
    pass


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


BASE_DIR = Path(__file__).resolve().parent.parent
# Vercel sets VERCEL in its functions; only /tmp is writable there.
ON_VERCEL = bool(os.environ.get("VERCEL"))
DATA_DIR = Path(os.environ.get("DATA_DIR", "/tmp/starwars-data" if ON_VERCEL else BASE_DIR / "data"))
DB_PATH = Path(os.environ.get("DB_PATH", DATA_DIR / "paperagent.db"))

# Times on the dashboard and in run logs are shown in this zone (stored as UTC).
TIMEZONE = ZoneInfo(os.environ.get("DISPLAY_TIMEZONE", "Asia/Seoul"))

# Heroku sets DYNO on every dyno; its filesystem is wiped on each restart.
ON_HEROKU = "DYNO" in os.environ
# Fly.io sets FLY_APP_NAME on its machines (one always-on machine runs everything).
ON_FLY = bool(os.environ.get("FLY_APP_NAME"))


def _clean_credentials(url: str) -> str:
    """Fix the two usual mistakes in a pasted connection string: the [ ] left
    around the password from "[YOUR-PASSWORD]", and characters such as @ : / # ?
    in the password that must be percent-encoded. The host comes after the LAST
    @, so whatever the password holds, it stays the password."""
    from urllib.parse import quote, unquote

    scheme, sep, rest = url.partition("://")
    if not sep or "@" not in rest:
        return url
    creds, _, host = rest.rpartition("@")
    user, colon, password = creds.partition(":")
    if not colon:
        return url
    password = password.strip()
    if password.startswith("[") and password.endswith("]"):
        password = password[1:-1]
    return f"{scheme}://{user}:{quote(unquote(password), safe='')}@{host}"


def database_url() -> str:
    """DATABASE_URL (Supabase or any Postgres) or a local SQLite file."""
    url = (os.environ.get("DATABASE_URL") or "").strip().strip("'\"")
    if not url:
        return f"sqlite:///{DB_PATH}"
    # postgres:// and postgresql:// URLs: SQLAlchemy wants an explicit driver.
    if url.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return _clean_credentials(url)


def masked_database_url() -> str:
    """The database address with the password hidden, for error messages."""
    import re

    return re.sub(r"(://[^:/@]*:)(.*)@", r"\1****@", database_url())


# Where card images and figures live: "local" (DATA_DIR) or "db" (blobs table).
# Defaults to "db" whenever a Postgres DATABASE_URL is set, because the dyno
# filesystem does not survive restarts.
# Supabase Storage (a private bucket) for card images, clips and figures.
def _supabase_url(raw: str) -> str:
    """The project address (https://<ref>.supabase.co) whatever was pasted: the
    REST URL (.../rest/v1), the storage URL (.../storage/v1) or a bare host."""
    from urllib.parse import urlparse

    raw = (raw or "").strip().strip("'\"")
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    u = urlparse(raw)
    return f"{u.scheme}://{u.netloc}" if u.netloc else ""


SUPABASE_URL = _supabase_url(os.environ.get("SUPABASE_URL", ""))
SUPABASE_SERVICE_ROLE_KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "")
SUPABASE_BUCKET = os.environ.get("SUPABASE_BUCKET", "starwars")
STORAGE_BACKEND = os.environ.get("STORAGE_BACKEND") or (
    "supabase" if SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY else "db" if os.environ.get("DATABASE_URL") else "local")

# --- Claude: one model per job, priced to what the job needs ----------------
# reader  - reads the whole PDF (the big input) and writes factual English notes
# judge   - scores methodology and novelty from those notes (the decision that matters)
# writer  - turns notes + verdict into the Korean review and card copy
# screen  - rates titles/abstracts for relevance
JUDGE_MODEL = os.environ.get("JUDGE_MODEL") or os.environ.get("CLAUDE_MODEL") or "claude-opus-5-5"
READER_MODEL = os.environ.get("READER_MODEL", "claude-haiku-5-5")
WRITER_MODEL = os.environ.get("WRITER_MODEL", "claude-sonnet-5-5")
SCREEN_MODEL = os.environ.get("SCREEN_MODEL", "claude-haiku-5-5")
JUDGE_EFFORT = os.environ.get("JUDGE_EFFORT", "high")
READER_EFFORT = os.environ.get("READER_EFFORT", "low")
WRITER_EFFORT = os.environ.get("WRITER_EFFORT", "low")
# Server-side refusal fallback (Claude API only; Opus/Sonnet/Fable). Set 0 on Bedrock/Vertex/Foundry.
CLAUDE_FALLBACKS = os.environ.get("CLAUDE_FALLBACKS", "1") == "1"

# USD per million tokens (input, output), for the cost shown on the dashboard.
# Haiku 5.5 has a higher rate card for prompts over 100K tokens.
MODEL_PRICES = {
    "claude-fable-5-1": (10.0, 50.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}
HAIKU_LONG_PROMPT_PRICES = (0.50, 2.50)

# --- Pipeline defaults (overridable from the dashboard settings page) -----
DEFAULT_INTERVAL_HOURS = _env_int("FETCH_INTERVAL_HOURS", 12)
DEFAULT_LOOKBACK_DAYS = _env_int("LOOKBACK_DAYS", 3)
DEFAULT_MAX_PER_SOURCE = _env_int("MAX_PER_SOURCE", 40)
DEFAULT_MAX_FULL_READS = _env_int("MAX_FULL_READS", 3)
DEFAULT_MIN_RELEVANCE = _env_float("MIN_RELEVANCE", 7.0)
# TECH card news: how many posts per run, and how interesting an item must be (0-10)
DEFAULT_TECH_PER_RUN = _env_int("TECH_PER_RUN", 2)
DEFAULT_TECH_MIN_INTEREST = _env_float("TECH_MIN_INTEREST", 7.0)
DEFAULT_TECH_LOOKBACK_DAYS = _env_int("TECH_LOOKBACK_DAYS", 1)  # how far back to collect (1 = today, 7 = this week)
DEFAULT_TECH_MAX_PER_SOURCE = _env_int("TECH_MAX_PER_SOURCE", 15)
DEFAULT_TECH_SOURCES = [s.strip() for s in os.environ.get("TECH_SOURCES", "github,hn,geeknews,hf").split(",") if s.strip()]
# In-process scheduler. Off by default on Heroku, where the Heroku Scheduler
# add-on runs `python -m paperagent run --if-due` instead.
SCHEDULER_ENABLED = os.environ.get("SCHEDULER_ENABLED", "0" if ON_HEROKU or ON_VERCEL else "1") == "1"

# Where runs happen. "local": in a thread of this server (one always-on machine,
# e.g. Fly.io). "remote": the dashboard only queues the work (jobs table) for a
# separate `python -m paperagent worker` - for serverless hosts such as Vercel,
# where it is the default.
WORKER_MODE = os.environ.get("WORKER_MODE") or ("remote" if ON_VERCEL else "local")
# Starting the worker right away (workflow_dispatch). Without a token the queued
# work waits for the worker's next scheduled run.
GITHUB_DISPATCH_TOKEN = os.environ.get("GITHUB_DISPATCH_TOKEN", "")
GITHUB_REPO = os.environ.get("GITHUB_REPO", "SeonGyuJang/STAR_WARS")
WORKER_WORKFLOW = os.environ.get("WORKER_WORKFLOW", "worker.yml")
WORKER_REF = os.environ.get("WORKER_REF", "main")

# --- External services ----------------------------------------------------
# OpenAlex asks for a contact address to use its "polite pool".
OPENALEX_MAILTO = os.environ.get("OPENALEX_MAILTO", "")
SEMANTIC_SCHOLAR_API_KEY = os.environ.get("SEMANTIC_SCHOLAR_API_KEY", "")
HTTP_USER_AGENT = os.environ.get(
    "HTTP_USER_AGENT", "STARWARS-Research/1.0 (paper digest bot; +https://github.com/SeonGyuJang/STAR_WARS)"
)

# --- Dashboard ------------------------------------------------------------
def _secret_key():
    """SECRET_KEY, or one derived from the admin password and database so every
    serverless instance signs sessions the same way."""
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    if os.environ.get("ADMIN_PASSWORD"):
        import hashlib

        return hashlib.sha256(("star-wars:" + os.environ["ADMIN_PASSWORD"] + os.environ.get("DATABASE_URL", "")).encode()).hexdigest()
    return "change-me"


SECRET_KEY = _secret_key()
# When set, adding/removing keywords & journals and manual runs require login.
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
SITE_NAME = os.environ.get("SITE_NAME", "STAR WARS")

# --- Brand / card news ------------------------------------------------------
# STAR WARS = Smart Topic Analysis & Rating : Worthwise Article Research System
CARD_BRAND = os.environ.get("CARD_BRAND", "STAR WARS")
CARD_HANDLE = os.environ.get("CARD_HANDLE", "@starwars.research")
# Instagram allows 5 hashtags per post (since Dec 2025). The fixed, widely
# searched ones come first; the AI adds tags for the paper's own field.
CARD_HASHTAG_LIMIT = int(os.environ.get("CARD_HASHTAG_LIMIT", "5"))
CARD_BASE_HASHTAGS = [t.strip() for t in os.environ.get("CARD_BASE_HASHTAGS", "#인공지능,#AI,#논문리뷰").split(",") if t.strip()]
CARD_TECH_BASE_HASHTAGS = [t.strip() for t in os.environ.get("CARD_TECH_BASE_HASHTAGS", "#IT,#테크,#개발자").split(",") if t.strip()]
BRAND_TAGLINE = os.environ.get("BRAND_TAGLINE", "Smart Topic Analysis & Rating · Worthwise Article Research System")
# (initial letter, rest of word) pairs spelled out on the closing slide
BRAND_ACRONYM = [
    ("S", "mart"), ("T", "opic"), ("A", "nalysis &"), ("R", "ating"),
    ("W", "orthwise"), ("A", "rticle"), ("R", "esearch"), ("S", "ystem"),
]
CHROMIUM_EXECUTABLE = os.environ.get("CHROMIUM_EXECUTABLE", "")
# Optional: raises the GitHub API limit used as the GitHub Trending fallback
GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")

# Card editing: a Figma personal access token (file_content:read) to import edited
# frames, and a token for Claude Code to send edited cards through /api/admin/...
FIGMA_TOKEN = os.environ.get("FIGMA_TOKEN", "")
ADMIN_API_TOKEN = os.environ.get("ADMIN_API_TOKEN", "")
# Reading skills (paperagent/skills): the rules every paper and tech stage follows. 0 turns them off.
SKILLS_ENABLED = os.environ.get("SKILLS_ENABLED", "1").lower() not in ("0", "false", "no", "off")

# Video card slides (MP4) need ffmpeg: the system one, else imageio-ffmpeg's bundled binary.
VIDEO_CARDS = os.environ.get("VIDEO_CARDS", "1").lower() not in ("0", "false", "no", "off")
FFMPEG_EXECUTABLE = os.environ.get("FFMPEG_EXECUTABLE", "")

DATA_DIR.mkdir(parents=True, exist_ok=True)
