#!/usr/bin/env python3
"""
backend/job_agent.py - headless cloud job scraper for GitHub Actions ($0/month).

Each run:
  1. load backend/config.json, then overlay config/settings.json (pushed from the phone app)
  2. scrape enabled sources (ISRO page, Google News RSS, LinkedIn guest search, custom RSS)
  3. filter for B.Tech tech roles; skip anything already in backend/state/seen.json
  4. enrich new govt matches from the notice page / PDF (deadline, degree, GATE)
  5. write mobile_app/data/jobs.json (the PWA feed) and the dedupe state
  6. notify: Web Push digest (VAPID) and/or Telegram

Local commands:
  python backend/job_agent.py --dry-run       scrape + print; writes nothing, notifies nobody
  python backend/job_agent.py --seed          store everything, notify nobody
  python backend/job_agent.py --gen-vapid     create Web Push keys for GitHub secrets
  python backend/job_agent.py --test-notify   send a test push / Telegram using env secrets

Environment (GitHub Actions secrets):
  VAPID_PRIVATE_KEY, VAPID_PUBLIC_KEY, VAPID_SUBJECT   Web Push signing keys (--gen-vapid)
  WEB_PUSH_SUBSCRIPTIONS                              JSON copied from the app (object or list)
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID                optional Telegram channel
  NOTIFY_MODE   auto (default: push, Telegram if push fails) | push | telegram | both | none
  APP_URL       optional; defaults to https://<owner>.github.io/<repo>/
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import io
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus, urljoin, urlsplit, urlunsplit

try:
    import feedparser
    import requests
    from bs4 import BeautifulSoup
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
except ImportError as exc:  # pragma: no cover
    sys.exit(f"Missing dependency '{exc.name}'. Run: pip install -r backend/requirements.txt")

try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover
    PdfReader = None

# --------------------------------------------------------------------------- paths & limits
ROOT = Path(__file__).resolve().parent.parent
CONFIG_DEFAULT = ROOT / "backend" / "config.json"
CONFIG_OVERRIDE = ROOT / "config" / "settings.json"
STATE_PATH = ROOT / "backend" / "state" / "seen.json"
FEED_PATH = ROOT / "mobile_app" / "data" / "jobs.json"
JD_PATH = ROOT / "mobile_app" / "data" / "jd.json"     # job descriptions for the app's tailoring screen

JD_MAX_CHARS = 5000
MAX_JD_FETCH_PER_RUN = 15         # LinkedIn description requests per run
NEWS_DUP_DAYS = 21                # window for near-duplicate news headlines
STALE_ROW_FACTOR = 3              # table rows with only an opening date older than max_post_age_days*3 are dropped
HTTP_TIMEOUT = 25
REQUEST_DELAY_SEC = 2.0
MAX_ENRICH_PER_RUN = 12
MAX_DOWNLOAD_BYTES = 6_000_000
MAX_TELEGRAM_PER_RUN = 8
SEEN_RETENTION_DAYS = 45          # news/LinkedIn items never resurface after this
FEED_MAX_JOBS = 300
FEED_MAX_AGE_DAYS = 45            # for jobs without a deadline
FEED_EXPIRED_GRACE_DAYS = 3
TELEGRAM_MAX_LEN = 4096
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 personal-job-radar/2.0")

log = logging.getLogger("job_agent")


def gnews(query: str) -> str:
    return "https://news.google.com/rss/search?q=" + quote_plus(query) + "&hl=en-IN&gl=IN&ceid=IN:en"


BUILTIN_SOURCES: list[dict] = [
    {"id": "isro", "name": "ISRO Current Opportunities", "type": "html_rows", "sector": "Govt",
     "org": "ISRO", "url": "https://www.isro.gov.in/ViewAllOpportunities.html"},
    {"id": "news_drdo", "name": "News: DRDO/RAC Scientist B", "type": "rss", "sector": "Govt", "org": "DRDO",
     "url": gnews('(DRDO OR RAC) "Scientist B" recruitment when:14d')},
    {"id": "news_nic", "name": "News: NIC/NIELIT Scientist", "type": "rss", "sector": "Govt", "org": "NIC",
     "url": gnews('(NIC OR NIELIT) ("Scientist B" OR "Scientific Officer" OR "Scientific Assistant") recruitment when:14d')},
    {"id": "news_upsc", "name": "News: UPSC technical", "type": "rss", "sector": "Govt", "org": "UPSC",
     "url": gnews('UPSC recruitment ("B.Tech" OR "B.E." OR "computer" OR "programmer" OR "scientist") when:14d')},
    {"id": "news_ssc", "name": "News: SSC technical", "type": "rss", "sector": "Govt", "org": "SSC",
     "url": gnews('SSC notification ("Scientific Assistant" OR "computer" OR "IT") when:14d')},
    {"id": "news_bank_it", "name": "News: IBPS/Bank IT Officer", "type": "rss", "sector": "Govt", "org": "IBPS/Banks",
     "url": gnews('("IT Officer" OR "Specialist Officer IT") recruitment notification when:14d')},
    {"id": "news_state_psc", "name": "News: State PSC programmer/IT", "type": "rss", "sector": "Govt", "org": "State PSC",
     "url": gnews('PSC recruitment ("Assistant Programmer" OR "Programmer" OR "System Analyst" OR "IT Officer") when:14d')},
    {"id": "news_psu_get", "name": "News: PSU Engineer Trainee", "type": "rss", "sector": "Govt", "org": "PSU",
     "url": gnews('("Graduate Engineer Trainee" OR "Engineer Trainee") recruitment "Computer Science" when:14d')},
    # Public guest endpoint, no login. Against LinkedIn's User Agreement, and cloud (Azure) IPs are
    # blocked far more often than home IPs - expect this source to fail on some runs.
    {"id": "linkedin", "name": "LinkedIn (guest search)", "type": "linkedin", "sector": "Private", "org": "",
     "location": "India", "experience_filter": "1,2",
     "keywords": ["Software Engineer fresher", "SDE 1", "Junior Software Engineer",
                  "QA Engineer", "Technical Support Engineer", "Systems Analyst"]},
]

ORG_HINTS = ["ISRO", "DRDO", "RAC", "NIC", "NIELIT", "UPSC", "SSC", "IBPS", "SBI", "RBI", "NABARD", "SIDBI",
             "BEL", "BHEL", "ONGC", "NTPC", "IOCL", "GAIL", "HAL", "BARC", "CDAC", "C-DAC", "ECIL", "NPCIL",
             "AAI", "SAIL", "PGCIL", "POWERGRID", "Power Grid", "NHPC", "SJVN", "Coal India", "RITES", "IRCTC",
             "DMRC", "BSNL", "CSIR", "HPSC", "UPPSC", "MPSC", "MPPSC", "TNPSC", "KPSC", "RPSC", "BPSC", "WBPSC",
             "OPSC", "APPSC", "TSPSC", "GPSC", "PPSC", "JKPSC", "Kerala PSC", "Bank of Baroda", "Canara Bank",
             "Punjab National Bank", "Union Bank", "Indian Bank"]


# --------------------------------------------------------------------------- text utilities
def clean_text(text: str) -> str:
    text = html.unescape(text or "")
    for a, b in (("‘", "'"), ("’", "'"), ("“", '"'), ("”", '"'),
                 ("–", "-"), ("—", "-"), ("\xa0", " ")):
        text = text.replace(a, b)
    return re.sub(r"\s+", " ", text).strip()


def strip_html(fragment: str) -> str:
    return clean_text(BeautifulSoup(fragment or "", "html.parser").get_text(" "))


def clean_multiline(text: str) -> str:
    """Like clean_text but keeps line breaks (job descriptions read better with bullets intact)."""
    lines = [clean_text(line) for line in (text or "").replace("\r", "").split("\n")]
    out, blank = [], False
    for line in lines:
        if line:
            out.append(line)
            blank = False
        elif not blank and out:
            out.append("")
            blank = True
    return "\n".join(out).strip()


def norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def normalize_url(url: str) -> str:
    parts = urlsplit((url or "").strip())
    if "linkedin.com" in parts.netloc:
        query = ""
    else:
        query = "&".join(p for p in parts.query.split("&")
                         if p and not p.lower().startswith(("utm_", "trk", "refid", "trackingid")))
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), query, ""))


@lru_cache(maxsize=4096)
def _kw_re(keyword: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])" + re.escape(clean_text(keyword).lower()) + r"(?![a-z0-9])")


def first_kw(text: str, keywords: list[str]) -> str | None:
    low = (text or "").lower()
    return next((kw for kw in keywords if kw and _kw_re(kw).search(low)), None)


def all_kws(text: str, keywords: list[str]) -> list[str]:
    low = (text or "").lower()
    return [kw for kw in keywords if kw and _kw_re(kw).search(low)]


def short_err(exc: Exception) -> str:
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f"HTTP {exc.response.status_code}"
    return f"{type(exc).__name__}: {str(exc)[:160]}"


# --------------------------------------------------------------------------- dates
_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sept?|oct|nov|dec)[a-z]*\.?"
_DATE_NUM = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b")
_DATE_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s-]+" + _MON + r"[\s,-]+(\d{4})\b", re.I)
_DATE_MDY = re.compile(r"\b" + _MON + r"\s+(\d{1,2})(?:st|nd|rd|th)?\s*,?\s*(\d{4})\b", re.I)
_DEADLINE_CTX = re.compile(r"(last\s+date|closing\s+date|end\s+date|apply\s+(?:by|before|till)|deadline|"
                           r"on\s+or\s+before|extended\s+(?:till|up\s*to|upto))", re.I)


def _mk_date(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d) if 2000 <= y <= 2100 else None
    except ValueError:
        return None


def parse_dates(text: str) -> list[date]:
    """Dates in order of appearance; numeric dates read as DD-MM-YYYY (Indian notices)."""
    found = []
    for m in _DATE_NUM.finditer(text):
        if dt := _mk_date(int(m.group(3)), int(m.group(2)), int(m.group(1))):
            found.append((m.start(), dt))
    for m in _DATE_DMY.finditer(text):
        if dt := _mk_date(int(m.group(3)), _MONTHS[m.group(2).lower()[:3]], int(m.group(1))):
            found.append((m.start(), dt))
    for m in _DATE_MDY.finditer(text):
        if dt := _mk_date(int(m.group(3)), _MONTHS[m.group(1).lower()[:3]], int(m.group(2))):
            found.append((m.start(), dt))
    return [d for _, d in sorted(found, key=lambda x: x[0])]


def extract_deadline(text: str, row_mode: bool = False) -> date | None:
    candidates = [ds[0] for m in _DEADLINE_CTX.finditer(text)
                  if (ds := parse_dates(text[m.end(): m.end() + 90]))]
    if candidates:
        return max(candidates)          # conservative: never expire a live job early
    if row_mode:
        dates = parse_dates(text)
        if len(dates) >= 2:             # table row: opening date ... last date
            return max(dates)
    return None


# --------------------------------------------------------------------------- eligibility
_BTECH_RE = re.compile(r"\bb\.?\s?tech\b|bachelor'?s?\s+(?:degree\s+)?(?:of|in)\s+(?:engineering|technology)"
                       r"|engineering\s+graduates?|graduate\s+engineers?", re.I)
_BE_RE = re.compile(r"\bB\.\s?E\.?(?=[\s/,);]|$)|\bBE\s*/|\bBE\s*\(")   # case-sensitive on purpose
_ANY_GRAD_RE = re.compile(r"\bany\s+graduat|\bgraduation\b|bachelor'?s?\s+degree", re.I)
_DIPLOMA_RE = re.compile(r"\bdiploma\b|\bITI\b|\b10th\s+pass|\b12th\s+pass", re.I)
_PG_RE = re.compile(r"\bm\.?\s?tech\b|\bm\.?\s?sc\b|\bph\.?\s?d\b", re.I)
_GATE_RE = re.compile(r"\bGATE\b")
_EXP_RE = [
    re.compile(r"(\d{1,2})\s*(?:\+|plus)?\s*(?:(?:-|to)\s*\d{1,2}\s*)?\+?\s*(?:years?|yrs?)\.?\s*(?:of\s+)?"
               r"(?:relevant\s+|work\s+|professional\s+|industry\s+|hands-on\s+)?(?:experience|exp\b)", re.I),
    re.compile(r"experience\s*(?:of|:|-)?\s*(?:minimum\s+|min\.?\s+|at\s+least\s+)?(\d{1,2})\s*\+?\s*(?:years?|yrs?)", re.I),
]


def detect_degree(text: str) -> tuple[str, list[str]]:
    notes = ["GATE score mentioned"] if _GATE_RE.search(text) else []
    if _BTECH_RE.search(text) or _BE_RE.search(text):
        return "B.Tech / B.E. mentioned", notes
    if _ANY_GRAD_RE.search(text):
        return "Any graduate (B.Tech should qualify)", notes
    if _DIPLOMA_RE.search(text):
        return "Diploma/ITI mentioned - check if B.Tech is accepted", notes
    if _PG_RE.search(text):
        return "PG degree mentioned - check if B.Tech qualifies", notes
    return "Not stated - verify on link", notes


def min_years_required(text: str) -> int | None:
    years = [int(m.group(1)) for rx in _EXP_RE for m in rx.finditer(text)]
    return min(years) if years else None


# --------------------------------------------------------------------------- model
@dataclass
class Job:
    title: str
    url: str
    org: str
    sector: str
    source: str
    source_id: str = ""
    location: str = ""
    posted: str = ""
    deadline: str = ""
    description: str = ""
    degree_info: str = ""
    notes: str = ""
    score: int = 0
    matched: bool = False
    reason: str = ""
    row_mode: bool = False
    has_detail: bool = True      # False when the only link is the listing page itself
    jd: str = ""                 # full description / eligibility text for tailoring

    @property
    def uid(self) -> str:
        return hashlib.sha1(f"{normalize_url(self.url)}|{norm_key(self.title)}".encode()).hexdigest()[:16]

    @property
    def hashes(self) -> tuple[str, str]:
        tkey = norm_key(self.title)[:150] + "|" + norm_key(self.org)[:60]
        return self.uid, "t" + hashlib.sha1(tkey.encode()).hexdigest()[:15]

    def to_feed(self, first_seen: str) -> dict:
        return {"id": self.uid, "title": self.title[:400], "org": self.org, "sector": self.sector,
                "url": self.url, "source": self.source, "source_id": self.source_id,
                "location": self.location, "posted": self.posted[:10], "deadline": self.deadline,
                "degree": self.degree_info, "notes": self.notes, "score": self.score,
                "is_news": "news.google.com" in self.url, "summary": self.description[:280],
                "has_jd": bool(self.jd), "first_seen": first_seen}


# --------------------------------------------------------------------------- config
LIST_KEYS = {"role_keywords", "tech_keywords", "my_branch_aliases", "other_disciplines",
             "exclude_title_keywords", "non_target_post_keywords", "linkedin_keywords", "custom_rss"}
INT_KEYS = {"max_experience_years": (0, 30), "max_post_age_days": (1, 120), "min_score": (0, 20)}
BOOL_MAP_KEYS = {"sources_enabled", "sectors_enabled"}


def load_config() -> dict:
    try:
        cfg = json.loads(CONFIG_DEFAULT.read_text(encoding="utf-8"))
    except FileNotFoundError:
        sys.exit(f"Missing {CONFIG_DEFAULT}")
    except json.JSONDecodeError as exc:
        sys.exit(f"{CONFIG_DEFAULT} is invalid JSON (line {exc.lineno}): {exc.msg}")
    if not CONFIG_OVERRIDE.exists():
        return cfg
    try:
        override = json.loads(CONFIG_OVERRIDE.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        log.error("Ignoring config/settings.json (invalid JSON, line %s): %s", exc.lineno, exc.msg)
        return cfg
    applied = []
    for key, val in (override or {}).items():   # app-written data: validate every key
        if key in LIST_KEYS and isinstance(val, list):
            cfg[key] = [clean_text(str(v))[:120] for v in val if str(v).strip()][:200]
        elif key in INT_KEYS and isinstance(val, (int, float)):
            lo, hi = INT_KEYS[key]
            cfg[key] = max(lo, min(hi, int(val)))
        elif key in BOOL_MAP_KEYS and isinstance(val, dict):
            cfg[key] = {str(k): bool(v) for k, v in val.items()}
        elif not key.startswith("_"):
            log.warning("settings.json: ignored key '%s' (unknown or wrong type)", key)
            continue
        applied.append(key)
    log.info("Applied app settings: %s", ", ".join(applied) or "none")
    return cfg


def build_sources(cfg: dict) -> list[dict]:
    sources = [dict(s) for s in BUILTIN_SOURCES]
    for s in sources:
        if s["type"] == "linkedin" and cfg.get("linkedin_keywords"):
            s["keywords"] = cfg["linkedin_keywords"][:8]   # each keyword = 1 request
    for i, url in enumerate(cfg.get("custom_rss", [])[:10], 1):
        if url.startswith(("http://", "https://")):
            sources.append({"id": f"custom_{i}", "name": f"Custom RSS #{i}", "type": "rss",
                            "sector": "Private", "org": "", "url": url})
    enabled, sectors = cfg.get("sources_enabled", {}), cfg.get("sectors_enabled", {})
    for s in sources:
        s["enabled"] = bool(enabled.get(s["id"], True)) and bool(sectors.get(s["sector"], True))
    return sources


# --------------------------------------------------------------------------- state (dedupe)
def load_state() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return {"seen": dict(data.get("seen", {})), "static": dict(data.get("static", {}))}
    except FileNotFoundError:
        return {"seen": {}, "static": {}}
    except (json.JSONDecodeError, AttributeError) as exc:
        log.error("State file unreadable (%s) - starting fresh (this run will seed, not alert)", exc)
        return {"seen": {}, "static": {}}


def is_seen(state: dict, job: Job) -> bool:
    return any(h in state["seen"] or h in state["static"] for h in job.hashes)


def mark_seen(state: dict, job: Job, today: str) -> None:
    bucket = state["static"] if job.row_mode else state["seen"]   # static pages re-list old rows forever
    for h in job.hashes:
        bucket[h] = today


def save_state(state: dict) -> None:
    cutoff = (date.today() - timedelta(days=SEEN_RETENTION_DAYS)).isoformat()
    state["seen"] = {k: v for k, v in state["seen"].items() if v >= cutoff}
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps({"version": 2, **state}, sort_keys=True, separators=(",", ":")),
                          encoding="utf-8")


# --------------------------------------------------------------------------- HTTP
def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "en-IN,en;q=0.9"})
    retry = Retry(total=2, backoff_factor=2, status_forcelist=[500, 502, 503, 504],
                  allowed_methods=["GET"], raise_on_status=False)
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    return s


def http_get(http: requests.Session, url: str, **kw) -> requests.Response:
    resp = http.get(url, timeout=HTTP_TIMEOUT, **kw)
    resp.raise_for_status()
    return resp


# --------------------------------------------------------------------------- fetchers
def detect_org(title: str, fallback: str, extra: str = "") -> str:
    """Org named in the headline, then in the summary. The feed's own org is used only if the text
    actually mentions it: a PGCIL story found by the SSC query must not be labelled 'SSC'."""
    for text in (title, extra):
        for hint in ORG_HINTS:
            if text and re.search(r"(?<![A-Za-z])" + re.escape(hint) + r"(?![A-Za-z])", text):
                return hint
    tokens = re.findall(r"[A-Z]{3,}", fallback or "")
    if tokens and any(re.search(r"\b" + t + r"\b", f"{title} {extra}") for t in tokens):
        return fallback
    return "Govt (see notice)" if fallback else "Unknown"


def fetch_rss(src: dict, http: requests.Session, cfg: dict) -> list[Job]:
    feed = feedparser.parse(http_get(http, src["url"]).content)
    if feed.bozo and not feed.entries:
        raise ValueError(f"unparseable feed: {feed.bozo_exception}")
    cutoff = date.today() - timedelta(days=int(cfg.get("max_post_age_days", 21)))
    jobs = []
    for e in feed.entries:
        title, link = clean_text(e.get("title", "")), e.get("link", "")
        if not title or not link:
            continue
        posted = ""
        if e.get("published_parsed"):
            pdate = date(*e.published_parsed[:3])
            if pdate < cutoff:
                continue
            posted = pdate.isoformat()
        outlet = ""
        if "news.google.com" in src["url"] and " - " in title:
            title, outlet = title.rsplit(" - ", 1)
        summary = strip_html(e.get("summary", ""))[:3000]
        org = detect_org(title, src.get("org", ""), summary) if src["sector"] == "Govt" else (src.get("org") or "Unknown")
        jobs.append(Job(title=title, url=link, org=org, sector=src["sector"],
                        source=src["name"] + (f" ({outlet})" if outlet else ""), posted=posted,
                        description=summary))
    return jobs


_HEADER_RULES = [   # order matters: first unclaimed header cell that matches wins
    ("title", re.compile(r"\bpost|position|vacanc|designation|job\s*title|name\s+of", re.I)),
    ("org", re.compile(r"location|centre|center|unit|organi[sz]ation|department|office", re.I)),
    ("last", re.compile(r"last\s*date|closing|end\s*date|deadline", re.I)),
    ("open", re.compile(r"open|start|publish|issue|date\s+of\s+advt", re.I)),
    ("advt", re.compile(r"advt|advertisement|notification\s*no", re.I)),
]


def _header_columns(table) -> dict[str, int]:
    for tr in table.find_all("tr"):
        names = [clean_text(th.get_text(" ")) for th in tr.find_all("th")]
        if len(names) >= 3:
            cols: dict[str, int] = {}
            for key, rx in _HEADER_RULES:
                for i, name in enumerate(names):
                    if i not in cols.values() and rx.search(name):
                        cols[key] = i
                        break
            return cols
    return {}


def _table_jobs(src: dict, soup, cfg: dict) -> list[Job] | None:
    """Header-aware parsing: the 'Post' column is the title, 'Location' the org, 'Last Date' the deadline.
    Returns None when no table has a recognisable header (caller falls back to the generic parser)."""
    stale_before = (date.today() - timedelta(days=int(cfg.get("max_post_age_days", 21)) * STALE_ROW_FACTOR)).isoformat()
    jobs, found_header = [], False
    for table in soup.find_all("table"):
        cols = _header_columns(table)
        if "title" not in cols:
            continue
        found_header = True
        for tr in table.find_all("tr"):
            tds = tr.find_all("td")
            if not tds or len(tds) <= max(cols.values()):
                continue
            cell = lambda key: clean_text(tds[cols[key]].get_text(" ")) if key in cols else ""  # noqa: E731
            title = cell("title")
            if len(title) < 5:
                continue
            last_dates, open_dates = parse_dates(cell("last")), parse_dates(cell("open"))
            deadline = max(last_dates).isoformat() if last_dates else ""
            posted = open_dates[0].isoformat() if open_dates else ""
            if not deadline and posted and posted < stale_before:
                continue   # old row with no last date (the NE-SAC 2024/25 rows) - not an opening
            links = [a for a in tr.find_all("a", href=True) if not a["href"].startswith(("#", "javascript"))]
            loc = cell("org")
            jobs.append(Job(
                title=title[:400], url=urljoin(src["url"], links[-1]["href"]) if links else src["url"],
                org=f"{src.get('org', '')} - {loc}".strip(" -") if loc else src.get("org", ""),
                sector=src["sector"], source=src["name"], posted=posted, deadline=deadline,
                description=clean_text(tr.get_text(" "))[:3000], row_mode=True, has_detail=bool(links)))
    return jobs if found_header else None


def fetch_html_rows(src: dict, http: requests.Session, cfg: dict) -> list[Job]:
    soup = BeautifulSoup(http_get(http, src["url"]).text, "html.parser")
    table_jobs = _table_jobs(src, soup, cfg)
    if table_jobs is not None:
        return table_jobs
    rows = soup.select("tr") or soup.select("li")
    if not rows:
        raise ValueError("no <tr>/<li> rows found - page layout changed?")
    jobs = []
    for row in rows:
        text = clean_text(row.get_text(" "))
        if len(text) < 20 or not (parse_dates(text) or re.search(r"\badvt\b|advertisement", text, re.I)):
            continue
        if row.find("th") and not row.find("td"):
            continue
        links = [a for a in row.find_all("a", href=True) if not a["href"].startswith(("#", "javascript"))]
        cells = [clean_text(c.get_text(" ")) for c in row.find_all("td")]
        title, org = text, src.get("org", "")
        if len(cells) >= 2:   # no header: assume "Location | Post | ..." like most Indian notice tables
            title = cells[1] or text
            if cells[0]:
                org = f"{org} - {cells[0]}" if org else cells[0]
        jobs.append(Job(title=title[:400], url=urljoin(src["url"], links[-1]["href"]) if links else src["url"],
                        org=org, sector=src["sector"], source=src["name"], description=text[:3000], row_mode=True,
                        has_detail=bool(links)))
    return jobs


LINKEDIN_URL = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"


def fetch_linkedin(src: dict, http: requests.Session, cfg: dict) -> list[Job]:
    jobs = []
    for i, kw in enumerate(src.get("keywords", [])):
        params = {"keywords": kw, "location": src.get("location", "India"), "f_TPR": "r86400",
                  "f_E": src.get("experience_filter", "2"), "start": 0}
        resp = http.get(LINKEDIN_URL, params=params, timeout=HTTP_TIMEOUT)
        if resp.status_code in (429, 999, 401, 403):
            msg = f"LinkedIn blocked this runner (HTTP {resp.status_code}); common on cloud IPs"
            if i == 0:
                raise RuntimeError(msg)
            log.warning("%s - keeping %d results from earlier keywords", msg, len(jobs))
            break
        resp.raise_for_status()
        for card in BeautifulSoup(resp.text, "html.parser").select("li"):
            a = card.select_one("a.base-card__full-link") or card.find("a", href=True)
            t = card.select_one("h3.base-search-card__title") or card.find("h3")
            c = card.select_one("h4.base-search-card__subtitle") or card.find("h4")
            loc = card.select_one("span.job-search-card__location")
            tm = card.find("time")
            if a and t:
                jobs.append(Job(title=clean_text(t.get_text(" ")), url=a["href"].split("?")[0],
                                org=clean_text(c.get_text(" ")) if c else "Unknown company",
                                sector="Private", source=f"LinkedIn: {kw}",
                                location=clean_text(loc.get_text(" ")) if loc else "",
                                posted=tm.get("datetime", "") if tm else ""))
        time.sleep(REQUEST_DELAY_SEC + 1.5)
    return jobs


FETCHERS = {"rss": fetch_rss, "html_rows": fetch_html_rows, "linkedin": fetch_linkedin}


def linkedin_job_id(url: str) -> str:
    m = re.search(r"(\d{6,})$", urlsplit(url).path.rstrip("/"))
    return m.group(1) if m else ""


def fetch_linkedin_jd(http: requests.Session, url: str) -> str:
    """Full description from LinkedIn's public job-posting fragment (same guest API as the search)."""
    job_id = linkedin_job_id(url)
    if not job_id:
        return ""
    resp = http.get(f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{job_id}", timeout=HTTP_TIMEOUT)
    if resp.status_code in (429, 999):
        raise RuntimeError(f"LinkedIn blocked description fetch (HTTP {resp.status_code})")
    if resp.status_code != 200:
        return ""
    soup = BeautifulSoup(resp.text, "html.parser")
    body = soup.select_one(".show-more-less-html__markup") or soup.select_one(".description__text")
    if body is None:
        return ""
    for br in body.find_all("br"):
        br.replace_with("\n")
    for li in body.find_all("li"):
        li.insert_before("\n- ")
    for block in body.find_all(["p", "div", "ul", "ol", "h1", "h2", "h3", "strong"]):
        block.insert_after("\n")
    text = clean_multiline(body.get_text(""))
    criteria = [clean_text(li.get_text(" ")) for li in soup.select("li.description__job-criteria-item")]
    if criteria:
        text += "\n\n" + "\n".join(criteria)
    return text[:JD_MAX_CHARS]


# --------------------------------------------------------------------------- filtering
def title_rules(title: str, sector: str, summary: str, cfg: dict) -> tuple[str | None, str | None]:
    """Title-level rules shared by new items and by re-checking the existing feed after config changes.
    Returns (reject_reason, matched_role)."""
    title = clean_text(title)
    if hit := first_kw(title, cfg.get("exclude_title_keywords", [])):
        return f"excluded keyword: {hit}", None
    roles = cfg.get("role_keywords", [])
    role = first_kw(title, roles)
    if (noise := first_kw(title, cfg.get("non_target_post_keywords", []))) and not role:
        return f"non-target post: {noise}", None
    if not role and sector == "Govt":
        role = first_kw(clean_text(f"{title} {summary}"), roles)
    if not role:
        return "no target role", None
    others = all_kws(title, cfg.get("other_disciplines", []))
    if others and not first_kw(title, cfg.get("my_branch_aliases", [])):
        return f"other discipline only: {', '.join(others[:3])}", None
    return None, role


def evaluate(job: Job, cfg: dict, today: date | None = None) -> Job:
    today = today or date.today()
    blob = clean_text(f"{job.title} {job.description}")

    def reject(reason: str) -> Job:
        job.matched, job.reason = False, reason
        return job

    reason, role = title_rules(job.title, job.sector, job.description, cfg)
    if reason:
        return reject(reason)
    yrs = min_years_required(blob)
    if yrs is not None and yrs > int(cfg.get("max_experience_years", 2)):
        return reject(f"needs {yrs}+ yrs experience")

    job.degree_info, notes = detect_degree(blob)
    job.notes = "; ".join(dict.fromkeys(filter(None, [job.notes, *notes])))
    if not job.deadline:
        dl = extract_deadline(blob, row_mode=job.row_mode)
        job.deadline = dl.isoformat() if dl else ""
    if job.deadline and date.fromisoformat(job.deadline) < today:
        return reject("deadline passed")

    score = 5 + min(3, len(all_kws(blob, cfg.get("tech_keywords", []))))
    score += 2 if ("B.Tech" in job.degree_info or "Any graduate" in job.degree_info) else 0
    score -= 2 if ("Diploma" in job.degree_info or "PG degree" in job.degree_info) else 0
    job.score = score
    job.matched = score >= int(cfg.get("min_score", 5))
    job.reason = f"role: {role}" if job.matched else f"score {score} below min"
    return job


# --------------------------------------------------------------------------- enrichment
def fetch_text(http: requests.Session, url: str, depth: int = 0) -> str:
    resp = http.get(url, timeout=HTTP_TIMEOUT, stream=True)
    resp.raise_for_status()
    buf = io.BytesIO()
    for chunk in resp.iter_content(64 * 1024):
        buf.write(chunk)
        if buf.tell() > MAX_DOWNLOAD_BYTES:
            break
    data = buf.getvalue()
    if "pdf" in resp.headers.get("content-type", "").lower() or url.lower().endswith(".pdf"):
        if PdfReader is None:
            return ""
        return clean_text(" ".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages[:5]))
    soup = BeautifulSoup(data, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer"]):
        tag.decompose()
    text = clean_text(soup.get_text(" "))
    if depth == 0 and PdfReader is not None:
        for a in soup.find_all("a", href=True):
            label = clean_text(a.get_text(" ")).lower()
            if a["href"].lower().endswith(".pdf") and re.search(r"advt|advertisement|notification|detail", label):
                try:
                    text += " " + fetch_text(http, urljoin(url, a["href"]), depth=1)
                except Exception as exc:
                    log.debug("PDF fetch failed %s: %s", a["href"], exc)
                break
    return text[:60000]


_ELIG_RE = re.compile(r"essential\s+qualification|educational\s+qualification|eligibility|qualification", re.I)


def eligibility_window(text: str) -> str:
    """The part of a notice that matters for tailoring: from the eligibility section onwards."""
    m = _ELIG_RE.search(text)
    start = max(0, m.start() - 300) if m else 0
    return text[start:start + JD_MAX_CHARS]


def enrich(jobs: list[Job], http: requests.Session) -> None:
    # has_detail=False means the only URL is the listing page itself; reading it would mix
    # every other post's eligibility into this one (the old "Diploma/ITI + GATE" mislabels).
    targets = [j for j in jobs if j.matched and j.sector == "Govt" and j.has_detail
               and "news.google.com" not in j.url]
    for job in targets[:MAX_ENRICH_PER_RUN]:
        try:
            text = fetch_text(http, job.url)
        except Exception as exc:
            log.debug("enrich failed %s: %s", job.url, short_err(exc))
            continue
        if not text:
            continue
        job.jd = eligibility_window(text)
        if not job.deadline and (dl := extract_deadline(text)):
            job.deadline = dl.isoformat()
        if job.degree_info.startswith("Not stated"):
            job.degree_info, notes = detect_degree(text)
            job.notes = "; ".join(dict.fromkeys(filter(None, [job.notes, *notes])))
        elif _GATE_RE.search(text) and "GATE" not in job.notes:
            job.notes = "; ".join(filter(None, [job.notes, "GATE score mentioned"]))
        if job.deadline and date.fromisoformat(job.deadline) < date.today():
            job.matched, job.reason = False, "deadline passed (from notice)"
        time.sleep(REQUEST_DELAY_SEC)


def fetch_private_jds(jobs: list[Job], http: requests.Session, cfg: dict) -> None:
    """Pull full LinkedIn descriptions for new matches, then re-check experience and degree against
    the real text (search cards have no description, so '3+ years' roles slipped through before)."""
    targets = [j for j in jobs if j.matched and "linkedin.com" in j.url][:MAX_JD_FETCH_PER_RUN]
    max_exp = int(cfg.get("max_experience_years", 2))
    for job in targets:
        try:
            job.jd = fetch_linkedin_jd(http, job.url)
        except RuntimeError as exc:
            log.warning("%s - skipping remaining descriptions this run", exc)
            break
        except Exception as exc:
            log.debug("JD fetch failed %s: %s", job.url, short_err(exc))
            continue
        if job.jd:
            yrs = min_years_required(job.jd)
            if yrs is not None and yrs > max_exp:
                job.matched, job.reason = False, f"needs {yrs}+ yrs experience (from description)"
            else:
                job.degree_info, notes = detect_degree(job.jd)
                job.notes = "; ".join(dict.fromkeys(filter(None, [job.notes, *notes])))
        time.sleep(REQUEST_DELAY_SEC)


# --------------------------------------------------------------------------- near-duplicate news
_YEAR_RE = re.compile(r"^20\d\d$")
_DUP_STOP = set("""recruitment notification notice apply online last date extended extension posts post vacancy
vacancies out check details eligibility salary exam form released announced official link application
invites inviting candidates through government govt jobs job new latest update updates and for the with""".split())


def headline_tokens(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", title.lower())
            if len(w) > 2 and w not in _DUP_STOP and not _YEAR_RE.match(w)}


def is_near_duplicate(a: str, b: str) -> bool:
    """Two outlets covering one notice: 'POWERGRID Engineer Trainee ... 319 ET Posts' vs
    'PGCIL Engineer Trainee ... 319 Posts'. Different vacancy numbers => different notices."""
    ta, tb = headline_tokens(a), headline_tokens(b)
    if not ta or not tb:
        return False
    na, nb = {w for w in ta if w.isdigit()}, {w for w in tb if w.isdigit()}
    if na and nb and not na & nb:
        return False
    return len(ta & tb) / len(ta | tb) >= 0.5


# --------------------------------------------------------------------------- feed
def load_feed_jobs() -> list[dict]:
    try:
        return list(json.loads(FEED_PATH.read_text(encoding="utf-8")).get("jobs", []))
    except (FileNotFoundError, json.JSONDecodeError, AttributeError):
        return []


def load_jd_map() -> dict:
    try:
        data = json.loads(JD_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def build_feed(old: list[dict], new: list[dict], status: list[dict], cfg: dict) -> dict:
    today = date.today()
    expired_before = (today - timedelta(days=FEED_EXPIRED_GRACE_DAYS)).isoformat()
    stale_before = (today - timedelta(days=FEED_MAX_AGE_DAYS)).isoformat()
    by_id = {j.get("id"): j for j in old if isinstance(j, dict) and j.get("id")}
    by_id.update({j["id"]: j for j in new})
    keep, dropped = [], 0
    for j in by_id.values():
        alive = ((j.get("deadline") and j["deadline"] >= expired_before)
                 or (not j.get("deadline") and j.get("first_seen", "") >= stale_before))
        # re-apply today's title rules, so filter fixes also clean jobs already in the feed
        if alive and not title_rules(j.get("title", ""), j.get("sector", ""), j.get("summary", ""), cfg)[0]:
            keep.append(j)
        elif alive:
            dropped += 1
    if dropped:
        log.info("Removed %d existing feed jobs that fail the current filters", dropped)
    keep.sort(key=lambda j: j.get("first_seen", ""), reverse=True)
    public_cfg = {k: cfg.get(k) for k in sorted(LIST_KEYS | set(INT_KEYS) | BOOL_MAP_KEYS) if k in cfg}
    return {"version": 2, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "push_public_key": os.environ.get("VAPID_PUBLIC_KEY", ""), "sources": status,
            "config": public_cfg, "jobs": keep[:FEED_MAX_JOBS]}


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)   # atomic: the app never reads a half-written feed


# --------------------------------------------------------------------------- notifications
def app_url() -> str:
    if url := os.environ.get("APP_URL", "").strip():
        return url.rstrip("/") + "/"
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repo:
        owner, name = repo.split("/", 1)
        host = f"https://{owner.lower()}.github.io/"
        return host if name.lower() == f"{owner.lower()}.github.io" else f"{host}{name}/"
    return ""


def push_subscriptions() -> list[dict]:
    raw = os.environ.get("WEB_PUSH_SUBSCRIPTIONS", "").strip()
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        log.error("WEB_PUSH_SUBSCRIPTIONS secret is not valid JSON - copy it again from the app")
        return []
    subs = data if isinstance(data, list) else [data]
    return [s for s in subs if isinstance(s, dict) and s.get("endpoint") and isinstance(s.get("keys"), dict)]


def send_push(payload: dict) -> bool:
    priv, subs = os.environ.get("VAPID_PRIVATE_KEY", "").strip(), push_subscriptions()
    if not priv or not subs:
        log.info("Web Push not configured (VAPID_PRIVATE_KEY / WEB_PUSH_SUBSCRIPTIONS missing)")
        return False
    try:
        from pywebpush import WebPushException, webpush
    except ImportError:
        log.error("pywebpush not installed")
        return False
    subject = os.environ.get("VAPID_SUBJECT", "").strip() or "mailto:jobradar@example.com"
    ok = False
    for sub in subs:
        try:
            webpush(subscription_info=sub, data=json.dumps(payload), vapid_private_key=priv,
                    vapid_claims={"sub": subject},   # fresh dict each call: pywebpush mutates it
                    ttl=12 * 3600, timeout=HTTP_TIMEOUT)
            ok = True
        except WebPushException as exc:
            code = getattr(exc.response, "status_code", None)
            if code in (404, 410):
                log.error("Push subscription expired (HTTP %s). In the app: Settings > Notifications > "
                          "Enable, then update the WEB_PUSH_SUBSCRIPTIONS secret.", code)
            else:
                log.error("Web Push failed (HTTP %s): %s", code, str(exc)[:200])
        except Exception as exc:
            log.error("Web Push error: %s", short_err(exc))
    return ok


def tg_send(http: requests.Session, text: str) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        return False
    payload = {"chat_id": chat, "text": text[:TELEGRAM_MAX_LEN], "parse_mode": "HTML",
               "disable_web_page_preview": True}
    for attempt in range(1, 4):
        try:
            resp = http.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload, timeout=HTTP_TIMEOUT)
            body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        except requests.RequestException as exc:
            log.warning("Telegram network error (try %d): %s", attempt, str(exc).replace(token, "***"))
            time.sleep(3 * attempt)
            continue
        if resp.ok and body.get("ok"):
            return True
        if resp.status_code == 429:
            time.sleep(int(body.get("parameters", {}).get("retry_after", 5)) + 1)
            continue
        log.error("Telegram error %s: %s", resp.status_code, body.get("description", resp.text[:200]))
        return False
    return False


def fmt_deadline(iso: str) -> str:
    if not iso:
        return "Not found - check notice"
    d = date.fromisoformat(iso)
    left = (d - date.today()).days
    return f"{d:%d %b %Y} ({'today!' if left == 0 else f'{left} days left'})"


def telegram_text(job: Job) -> str:
    e = html.escape
    tag = "GOVT" if job.sector == "Govt" else "PRIVATE"
    label = "News article (official link inside)" if "news.google.com" in job.url else "Apply / official notice"
    lines = [f"<b>[{tag}]</b> {e(job.org or 'Unknown')}", f"<b>{e(job.title[:350])}</b>", "",
             f"Degree: {e(job.degree_info)}", f"Deadline: {e(fmt_deadline(job.deadline))}"]
    if job.location:
        lines.append(f"Location: {e(job.location)}")
    if job.notes:
        lines.append(f"Note: {e(job.notes)}")
    lines += [f'<a href="{e(job.url, quote=True)}">{label}</a>', f"<i>{e(job.source)}</i>"]
    return "\n".join(lines)


def notify(jobs: list[Job], http: requests.Session) -> None:
    mode = os.environ.get("NOTIFY_MODE", "auto").strip().lower() or "auto"
    if not jobs or mode == "none":
        return
    n = len(jobs)
    govt = sum(j.sector == "Govt" for j in jobs)
    body = " | ".join(f"{j.org.split(' - ')[0]}: {j.title[:55]}" for j in jobs[:3])
    body += f" (+{n - 3} more)" if n > 3 else ""
    payload = {"title": f"{n} new job match{'es' if n > 1 else ''} ({govt} govt, {n - govt} private)",
               "body": body[:240], "url": "./?tab=jobs&new=1", "tag": "job-digest"}

    pushed = send_push(payload) if mode in ("auto", "push", "both") else False
    if mode in ("telegram", "both") or (mode == "auto" and not pushed):
        sent = 0
        for job in sorted(jobs, key=lambda j: -j.score)[:MAX_TELEGRAM_PER_RUN]:
            if not tg_send(http, telegram_text(job)):
                break
            sent += 1
            time.sleep(1.1)
        if sent and n > sent and (url := app_url()):
            tg_send(http, f'+{n - sent} more matches - <a href="{html.escape(url)}">open JobRadar</a>')
        log.info("Telegram: %d messages sent", sent)
    if not pushed and mode == "push":
        log.warning("Push failed and NOTIFY_MODE=push - matches are only in the app feed this run")


# --------------------------------------------------------------------------- run
def step_summary(status: list[dict], jobs: list[Job], seeded: bool) -> None:
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = ["## JobRadar run", "", f"Seed run (no alerts): **{seeded}**", "",
             "| Source | OK | Items | New | Matched | Error |", "|---|---|---|---|---|---|"]
    for s in status:
        ok = "off" if not s["enabled"] else ("yes" if s["ok"] else "**no**")
        lines.append(f"| {s['name']} | {ok} | {s['items']} | {s['new']} | {s['matched']} | {s['error']} |")
    if jobs:
        lines += ["", "### New matches", ""] + [f"- [{j.title[:90]}]({j.url}) - {j.org}" for j in jobs[:40]]
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def run(args: argparse.Namespace) -> int:
    cfg = load_config()
    state = load_state()
    first_run = not state["seen"] and not state["static"]
    seed = args.seed or (first_run and not args.no_auto_seed)
    if seed and not args.seed:
        log.warning("No dedupe state found: this run SEEDS (feed is filled, no notifications).")

    http = make_session()
    today = date.today().isoformat()
    now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    new_matches: list[Job] = []
    status: list[dict] = []
    old_feed = load_feed_jobs()
    news_window = (date.today() - timedelta(days=NEWS_DUP_DAYS)).isoformat()
    recent_news = [j.get("title", "") for j in old_feed if j.get("is_news") and j.get("first_seen", "") >= news_window]

    for src in build_sources(cfg):
        entry = {"id": src["id"], "name": src["name"], "sector": src["sector"], "enabled": src["enabled"],
                 "ok": None, "items": 0, "new": 0, "matched": 0, "error": ""}
        status.append(entry)
        if not src["enabled"]:
            continue
        try:
            jobs = FETCHERS[src["type"]](src, http, cfg)
        except Exception as exc:
            entry.update(ok=False, error=short_err(exc))
            log.error("%-30s FAILED %s", src["name"], entry["error"])
            continue
        entry.update(ok=True, items=len(jobs))
        for job in jobs:
            job.source_id = src["id"]
            try:
                if is_seen(state, job):
                    continue
                evaluate(job, cfg)
                if job.matched and "news.google.com" in job.url:
                    dup = next((t for t in recent_news if is_near_duplicate(job.title, t)), None)
                    if dup:
                        job.matched, job.reason = False, f"duplicate of: {dup[:60]}"
                    else:
                        recent_news.append(job.title)
                mark_seen(state, job, today)
                entry["new"] += 1
                if job.matched:
                    entry["matched"] += 1
                    new_matches.append(job)
                log.debug("  %s %s | %s", "MATCH" if job.matched else "skip ", job.reason, job.title[:80])
            except Exception as exc:
                log.warning("Skipped one item from %s: %s", src["name"], short_err(exc))
        log.info("%-30s %3d items %3d new %3d matched", src["name"], entry["items"], entry["new"], entry["matched"])
        time.sleep(REQUEST_DELAY_SEC)

    enrich(new_matches, http)
    fetch_private_jds(new_matches, http, cfg)
    new_matches = [j for j in new_matches if j.matched]
    feed = build_feed(old_feed, [j.to_feed(now_iso) for j in new_matches], status, cfg)
    live_ids = {j["id"] for j in feed["jobs"]}
    jd_map = {k: v for k, v in load_jd_map().items() if k in live_ids}
    jd_map.update({j.uid: j.jd for j in new_matches if j.jd and j.uid in live_ids})

    enabled = [s for s in status if s["enabled"]]
    all_failed = bool(enabled) and all(s["ok"] is False for s in enabled)

    if args.dry_run:
        for j in new_matches:
            print(f"[{j.sector}] {j.org} | {j.title[:90]}\n   {j.degree_info} | {fmt_deadline(j.deadline)} | {j.url}")
        log.info("Dry run: %d new matches, feed would hold %d jobs. Nothing written.", len(new_matches), len(feed["jobs"]))
        return 1 if all_failed else 0

    write_json(FEED_PATH, feed)
    write_json(JD_PATH, jd_map)
    save_state(state)
    step_summary(status, new_matches, seed)
    if seed:
        log.info("Seeded. Feed has %d jobs; notifications start next run.", len(feed["jobs"]))
    elif not args.no_notify:
        notify(new_matches, http)
    log.info("Done: %d new matches, feed %d jobs, %d/%d sources OK.", len(new_matches), len(feed["jobs"]),
             sum(bool(s["ok"]) for s in enabled), len(enabled))
    if all_failed:
        log.error("Every enabled source failed - network problem or blocked runner.")
        return 1
    return 0


# --------------------------------------------------------------------------- helper commands
def gen_vapid() -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    b64u = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()  # noqa: E731
    priv = b64u(key.private_numbers().private_value.to_bytes(32, "big"))
    pub = b64u(key.public_key().public_bytes(serialization.Encoding.X962,
                                             serialization.PublicFormat.UncompressedPoint))
    print("Add these as GitHub repository secrets (Settings > Secrets and variables > Actions):\n")
    print(f"VAPID_PUBLIC_KEY={pub}")
    print(f"VAPID_PRIVATE_KEY={priv}")
    print("VAPID_SUBJECT=mailto:you@example.com")
    print("\nThe public key is not secret; the app reads it from the feed automatically.")


def test_notify() -> int:
    http = make_session()
    pushed = send_push({"title": "JobRadar test", "body": "Push notifications are working.",
                        "url": "./?tab=settings", "tag": "test"})
    tg = tg_send(http, "<b>JobRadar</b> test - Telegram is working.")
    print(f"Web Push: {'sent' if pushed else 'not sent'} | Telegram: {'sent' if tg else 'not sent'}")
    return 0 if (pushed or tg) else 1


def main() -> int:
    p = argparse.ArgumentParser(description="JobRadar cloud scraper")
    p.add_argument("--dry-run", action="store_true", help="scrape and print; write nothing; no alerts")
    p.add_argument("--seed", action="store_true", help="store listings without notifying")
    p.add_argument("--no-auto-seed", action="store_true", help="notify even when no state exists")
    p.add_argument("--no-notify", action="store_true", help="update feed/state but send nothing")
    p.add_argument("--gen-vapid", action="store_true", help="print a new VAPID key pair")
    p.add_argument("--test-notify", action="store_true", help="send a test push / Telegram message")
    p.add_argument("-v", "--verbose", action="store_true", help="log every skip reason")
    args = p.parse_args()

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    if args.gen_vapid:
        gen_vapid()
        return 0
    if args.test_notify:
        return test_notify()
    try:
        return run(args)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
