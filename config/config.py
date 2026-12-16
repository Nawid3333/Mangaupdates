import contextlib
import logging
import os
import sys
from logging.handlers import RotatingFileHandler

from dotenv import load_dotenv

from src import term


def configure_console() -> None:
    """Make stdout/stderr UTF-8 so a ✓ or ✗ can never crash the program.

    A Windows console that is not using UTF-8 -- a redirected run, or an older
    terminal -- encodes as cp1252, which has no ✗. On 2026-09-11 that turned a
    handled error into a crash: the "That option did not finish" message
    itself raised UnicodeEncodeError. The scrapers do the same thing here.

    Called at import time because this module is the earliest one every entry
    point (main.py, the test suite) pulls in.
    """
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]


configure_console()

# ==================== PROJECT HOME ====================
# Every path this program reads or writes -- .env, exports/, logs/ -- hangs off
# one directory, so there is a single thing to point somewhere else.
#
# Unset, it resolves to the repo checkout exactly as it always has, so running
# from a clone is byte-for-byte unchanged. MU_HOME overrides it, which is what
# makes an installed copy usable: in a venv this file sits inside
# site-packages, where no user can reasonably find a .env to edit.
_DEFAULT_HOME = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
BASE_DIR = os.path.abspath(os.environ.get("MU_HOME") or _DEFAULT_HOME)

# Load environment variables from the project home .env
ENV_FILE = os.path.join(BASE_DIR, ".env")
load_dotenv(ENV_FILE)


# The credentials template, written on first run by ensure_env_file(). This is
# the single source of truth for it: tests/test_env_bootstrap.py asserts that
# .env.example matches, so the shipped example cannot drift from what someone
# installing the package actually receives.
ENV_TEMPLATE = """# Mangaupdates Credentials
# Fill in the values below. This file is never committed.
MU_USERNAME=
MU_PASSWORD=

# Anime-Planet Username (Options 4 and 5)
# Public list export uses your profile URL: https://www.anime-planet.com/users/{AP_USERNAME}
AP_USERNAME=
"""


def ensure_env_file():
    """Write ENV_TEMPLATE to ENV_FILE if no .env exists there yet.

    Returns the path written, or None when a file was already present -- an
    existing .env is never read, altered or overwritten. Called from the CLI
    entry point rather than at import time, because importing this module must
    stay free of side effects: the test suite imports it constantly.
    """
    if os.path.exists(ENV_FILE):
        return None
    os.makedirs(os.path.dirname(ENV_FILE) or ".", exist_ok=True)
    with open(ENV_FILE, "w", encoding="utf-8") as handle:
        handle.write(ENV_TEMPLATE)
    return ENV_FILE


# Credentials
USERNAME = os.getenv("MU_USERNAME", "")
PASSWORD = os.getenv("MU_PASSWORD", "")

# Anime-Planet
AP_USERNAME = os.getenv("AP_USERNAME", "")

# Paths. MangaUpdates and Anime-Planet get separate export trees: option 1
# and option 4 share compare_exports/rotate_exports, and with one shared
# folder every run diffed against whichever site ran last -- a MangaUpdates
# run after an Anime-Planet run reported every MangaUpdates list as "NEW
# LIST" and every Anime-Planet list as "REMOVED" (and vice versa). Each
# site's own tree keeps its diffs and MAX_EXPORTS rotation independent.
EXPORTS_DIR = os.path.join(BASE_DIR, "exports")
AP_EXPORTS_DIR = os.path.join(BASE_DIR, "exports", "anime-planet")
# Option 5 reads Anime-Planet pages saved from a browser out of this folder.
# Created when option 5 first runs, not here: most runs never use it.
AP_IMPORT_DIR = os.path.join(BASE_DIR, "imports", "anime-planet")
LOGS_DIR = os.path.join(BASE_DIR, "logs")

# Ensure directories exist
os.makedirs(EXPORTS_DIR, exist_ok=True)
os.makedirs(LOGS_DIR, exist_ok=True)

# API
API_BASE_URL = "https://api.mangaupdates.com/v1"

# Export settings
MAX_EXPORTS = 3  # Number of dated export folders to keep
ITEMS_PER_PAGE = 100  # Items per API page request

# Retry settings
MAX_RETRIES = 3  # Number of retry attempts for API requests
RETRY_DELAY = 5  # Seconds between retries
# The longest Retry-After this program will sit through before a retry. A
# server asking for longer is not going to recover within one run, and the
# wait was unbounded: "Retry-After: 86400" slept every worker thread for a
# day with nothing on screen but one warning -- and Ctrl+C did not help,
# because the interpreter joins sleeping pool threads before it exits.
MAX_RETRY_AFTER = 120

# Related-series lookup settings
# One GET /series/{id} request is made per unique series in your lists, run
# concurrently across this many worker threads. There is no fixed per-request
# delay: MangaUpdates does not charge for this endpoint, and _api_request
# already backs off on real pushback (429, honoring Retry-After) rather than
# guessing a safe pace up front. Raise this for a faster run, lower it to be
# gentler on a very large account.
#
# Benchmarked live against the real API on 100 real series ids, each level
# measured 3 times in shuffled order so ordering drift could not fake a
# winner (median req/s): 8 -> 30.3, 10 -> 31.1, 12 -> 40.1, 16 -> 46.2,
# 20 -> 48.1. 16 is where the curve flattens; 20 buys 4% more for 25% more
# concurrent load.
#
# Reliability was the gate, not throughput. Across 1,500 requests the only
# two non-200s were single transient 503s -- one at 20 workers and one at 10,
# the level this was raised *from* -- so they are background noise, not the
# server pushing back at a threshold, and _api_request already retries 5xx.
# An earlier sweep over 150 ids agreed: 32 workers ran clean, 16 ran clean,
# and the single 503 that turned up landed at 24 -- after 32 had already
# passed, which is not how a load threshold behaves.
# Do not raise this further without re-running that measurement.
SERIES_LOOKUP_WORKERS = 16

# List-page settings
# Page 1 of a list reports total_hits, so the whole page range is known after
# one round trip; every list's first page is fetched at once and then every
# remaining page at once (export_all_lists). This caps how many of those page
# requests are in flight.
#
# Kept well below SERIES_LOOKUP_WORKERS on purpose: a page response carries
# up to ITEMS_PER_PAGE full records (~35 KB each here) against ~11 KB for a
# single series, and real accounts need only a handful of pages -- 10 for a
# 635-item, 5-list account, which 8 already clears in two round trips.
LIST_PAGE_WORKERS = 8

# Logging setup
LOG_FILE = os.path.join(LOGS_DIR, "mangaupdates_export.log")


def setup_logging():
    logger = logging.getLogger("mu_export")
    if logger.handlers:
        return logger
    logger.setLevel(logging.DEBUG)

    # Rotating file handler (5 MB, 3 backups). PlainFormatter strips any colour
    # a call site added for the console, so the file stays greppable.
    fh = RotatingFileHandler(LOG_FILE, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(term.PlainFormatter("%(asctime)s [%(levelname)s] %(message)s"))

    # Console handler: warnings yellow, errors red, criticals magenta.
    # Route to stdout so log lines and print()/input() share one ordered
    # stream; stderr would interleave with the menu prompt and echo input
    # mid-scroll.
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(term.ColorFormatter("%(message)s"))

    logger.addHandler(fh)
    logger.addHandler(ch)

    # Suppress noisy libraries
    for name in ("httpx", "httpcore", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)

    return logger
