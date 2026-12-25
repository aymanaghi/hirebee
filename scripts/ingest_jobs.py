#!/usr/bin/env python3
"""Collect public remote listings and atomically export the HireBee website feed.

No API keys, database service or third-party Python packages required.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from html import unescape
from pathlib import Path
import json
import os
import re
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

DAY = 86400
FEED_TTL = 2 * DAY
MAX_AGE = 14 * DAY
JOBICY_MAX_AGE = 7 * DAY
SOURCES = ("Jobicy", "Remotive", "Himalayas")
ROOT = Path(__file__).resolve().parents[1]
JOBICY = "https://jobicy.com/api/jobs"
REMOTIVE = "https://remotive.com/api/remote-jobs"
HIMALAYAS = "https://himalayas.app/jobs/api/search"
MAX_BYTES = 20 * 1024 * 1024


class IngestionError(Exception):
    """A source could not be collected reliably."""


def clean(value, limit=200):
    if not isinstance(value, str):
        return ""
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", value)).split())[:limit]


def parse_date(value):
    """Accept upstream ISO dates and Unix seconds; naive Remotive times are UTC."""
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        if isinstance(value, (int, float)):
            return int(value) if 0 < value < 10**11 else None
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None


def safe_source_url(value, source):
    """Preserve the provider's listing URL, but reject other hosts/protocols."""
    if not isinstance(value, str) or len(value) > 2048 or "\\" in value or any(c.isspace() for c in value):
        return None
    domain = {"Jobicy": "jobicy.com", "Remotive": "remotive.com", "Himalayas": "himalayas.app"}[source]
    try:
        parts = urlsplit(value)
        if (parts.scheme == "https" and parts.hostname in {domain, "www." + domain}
                and not parts.username and not parts.password and parts.port in {None, 443}
                and parts.path not in {"", "/"}):
            return value
    except ValueError:
        pass
    return None


def eligibility(location):
    """Only exact, unambiguous source metadata qualifies; no region inference."""
    value = clean(location).casefold().strip(" .")
    if value in {"worldwide", "anywhere", "global", "work from anywhere"}:
        return "worldwide"
    if value in {"lebanon", "lb"}:
        return "lebanon"
    return None


# A small extra safeguard, NOT comprehensive scam detection or legal eligibility.
# Reject obvious contradictions even if metadata says Worldwide.
BLOCKED_TEXT = re.compile(
    r"\b(?:excluding|except|not (?:available|eligible|open) (?:in|to))\s+lebanon\b"
    r"|\blebanon\s+(?:excluded|only excluded|not eligible)\b"
    r"|\b(?:u\.?s\.?a?\.?|united states|uk|united kingdom|eu|europe|canada|australia)"
    r"\s*(?:[- ]based)?\s+only\b"
    r"|\b(?:must|need to|required to)\s+(?:currently\s+)?(?:be based|reside|live)\s+in\s+(?!\s|lebanon\b)"
    r"|\b(?:pay (?:an? |the )?(?:application|upfront) fee|pay to apply|application fee (?:required|applies)|upfront fee (?:required|applies))\b",
    re.I,
)


def https_application_url(value):
    """Himalayas requires its applicationLink unchanged; accept HTTPS only."""
    if not isinstance(value, str) or not value or len(value) > 2048 or "\\" in value or any(c.isspace() for c in value):
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme == "https" and parts.hostname and not parts.username and not parts.password and parts.port in {None, 443}:
            return value
    except ValueError:
        pass
    return None


def himalayas_location(raw):
    """Validate country and standard timezone rather than assuming all EMEA jobs."""
    locations = raw.get("locationRestrictions")
    zones = raw.get("timezoneRestrictions")
    if not isinstance(locations, list) or not isinstance(zones, list):
        return None, "", "missing_location_metadata"
    if any(not isinstance(x, str) for x in locations):
        return None, "", "unrecognized_location_metadata"
    if locations and not any(x.casefold().strip() in {"lebanon", "lb"} for x in locations):
        return None, "", "location_not_confirmed"
    # Lebanon's standard offset is UTC+2; summer offset and schedule still need employer confirmation.
    if zones and not any((isinstance(z, (int, float)) and not isinstance(z, bool) and z == 2)
                         or (isinstance(z, str) and z.strip().upper() in {"UTC+2", "UTC+02:00", "+2", "+02:00", "2"})
                         for z in zones):
        return None, "", "timezone_not_compatible"
    if locations:
        return "lebanon", "Lebanon listed" + (" · timezone restrictions" if zones else ""), None
    if zones:
        return "lebanon", "Worldwide · timezone compatible with Lebanon", None
    return "worldwide", "Worldwide", None


def normalize_with_reason(raw, source, now):
    if not isinstance(raw, dict):
        return None, "invalid_record"
    if source == "Jobicy":
        keys = ("jobTitle", "companyName", "jobGeo", "jobIndustry",
                "pubDate", "jobDescription", "jobType")
        max_age = JOBICY_MAX_AGE
    elif source == "Remotive":
        keys = ("title", "company_name", "candidate_required_location", "category",
                "publication_date", "description", "job_type")
        max_age = MAX_AGE
    elif source == "Himalayas":
        keys = ("title", "companyName", "locationRestrictions", "categories",
                "pubDate", "description", "employmentType")
        max_age = MAX_AGE
    else:
        return None, "unknown_source"
    title, company, location, category, published, description, kind = (raw.get(k) for k in keys)
    title, company = clean(title), clean(company)
    if source == "Himalayas":
        geo, location, reason = himalayas_location(raw)
        if reason:
            return None, reason
        url = https_application_url(raw.get("applicationLink"))
        source_id = raw.get("guid")
        source_url = safe_source_url(source_id, source) or "https://himalayas.app/"
    else:
        location = clean(location)
        geo = eligibility(location)
        url = safe_source_url(raw.get("url"), source)
        source_id = raw.get("id")
        source_url = url
    pub = parse_date(published)
    expiry = parse_date(raw.get("expiryDate"))
    if (not title or not company or source_id is None or isinstance(source_id, bool)
            or not isinstance(source_id, (int, str)) or not str(source_id).strip()):
        return None, "missing_required_fields"
    if not geo:
        return None, "location_not_confirmed"
    if not url:
        return None, "invalid_listing_url"
    if pub is None or pub > now or (raw.get("expiryDate") not in (None, "") and expiry is None):
        return None, "invalid_date"
    if expiry is not None and expiry <= now:
        return None, "expired"
    if pub <= now - max_age:
        return None, "outside_recent_window"
    if BLOCKED_TEXT.search(clean(description, 100000) + " " + title):
        return None, "description_restriction_or_fee"
    if isinstance(category, list):
        category = next((x for x in category if isinstance(x, str) and x.strip()), "")
    if isinstance(kind, list):
        kind = ", ".join(clean(x, 40) for x in kind if isinstance(x, str))
    # Stable, Telegram-safe IDs; no user or employer-supplied executable markup.
    job_id = sha256(f"{source}:{source_id}".encode()).hexdigest()[:24]
    item = {
        "id": job_id, "t": title, "c": company, "l": location,
        "f": clean(category, 100) or "Other", "u": url, "s": source, "source_url": source_url, "d": pub,
        "r": True, "lb": False, "g": False, "eligibility": geo,
        "checked_at": now, "expires_at": min(now + FEED_TTL, pub + max_age, expiry or now + FEED_TTL),
        "employment_type": clean(kind, 80).replace("_", " "),
        "tailor_ready": False,
    }
    # Keep compensation only when explicitly supplied; never infer currency or period.
    if source == "Remotive":
        salary = clean(raw.get("salary"), 100)
    else:
        low, high = ((raw.get("minSalary"), raw.get("maxSalary")) if source == "Himalayas"
                     else (raw.get("salaryMin"), raw.get("salaryMax")))
        unit = clean(raw.get("currency" if source == "Himalayas" else "salaryCurrency"), 10)
        period = clean(raw.get("salaryPeriod"), 20)
        valid = lambda n: isinstance(n, (int, float)) and not isinstance(n, bool) and 0 < n < 10**10
        amounts = [f"{n:,.0f}" for n in (low, high) if valid(n)]
        salary = f"{unit} {' – '.join(dict.fromkeys(amounts))} / {period}" if amounts and unit and period else ""
    if salary:
        item["salary"] = salary
    return item, None


def normalize(raw, source, now):
    return normalize_with_reason(raw, source, now)[0]


def fetch_json(url):
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "HireBee/1.0 (public job discovery)"})
    try:
        with urlopen(request, timeout=30) as response:
            payload = response.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise IngestionError("Response exceeded size limit")
        result = json.loads(payload)
    except HTTPError as exc:
        hint = f"; retry after {exc.headers.get('Retry-After')}" if exc.code == 429 and exc.headers.get("Retry-After") else ""
        raise IngestionError(f"HTTP {exc.code}{hint}") from exc
    except (URLError, OSError, ValueError) as exc:
        raise IngestionError(f"Unable to read valid JSON: {type(exc).__name__}") from exc
    if not isinstance(result, dict) or result.get("success") is False or not isinstance(result.get("jobs"), list):
        raise IngestionError("Unexpected provider response")
    return result


def collect_jobicy(fetch=fetch_json, pause=time.sleep, max_pages=3):
    """Collect a bounded recent sample, following opaque cursors at <=1 req/s."""
    jobs, cursor, seen = [], None, set()
    for page in range(max_pages):
        params = {"count": 100, "geo": "anywhere"}
        if cursor:
            params["cursor"] = cursor
        if page:
            pause(1.1)
        data = fetch(JOBICY + "?" + urlencode(params))
        jobs.extend(data["jobs"])
        cursor = data.get("nextCursor")
        if not cursor:
            if data.get("hasMore"):
                raise IngestionError("Jobicy omitted next cursor")
            return jobs
        if not isinstance(cursor, str) or cursor in seen:
            raise IngestionError("Jobicy cursor is invalid or repeated")
        seen.add(cursor)
    return jobs


def collect_remotive(fetch=fetch_json):
    # Provider recommends at most four requests per day. One request per scan.
    return fetch(REMOTIVE + "?limit=200")["jobs"]


def collect_himalayas(fetch=fetch_json, pause=time.sleep, max_pages=3):
    """Use provider country filtering; pages may be short before the end."""
    jobs = []
    for page in range(1, max_pages + 1):
        if page > 1:
            pause(2)
        data = fetch(HIMALAYAS + "?" + urlencode({"country": "LB", "sort": "recent", "page": page}))
        rows = data["jobs"]
        if not rows:
            break
        jobs.extend(rows)
    return jobs


def identity(job):
    # Conservative cross-source duplicate key. Keep distinct locations rather than
    # assuming two different geographic variants of the same role are identical.
    return tuple(re.sub(r"[^\w]+", " ", job[k].casefold()).strip()
                 for k in ("c", "t", "eligibility"))


def build_feed(raw_by_source, now):
    candidates = []
    stats = {}
    for source, rows in raw_by_source.items():
        accepted, rejected = [], Counter()
        for row in rows:
            item, reason = normalize_with_reason(row, source, now)
            if item:
                accepted.append(item)
            else:
                rejected[reason] += 1
        candidates.extend(accepted)
        stats[source] = {"received": len(rows), "accepted": len(accepted), "rejected": dict(rejected)}
    candidates.sort(key=lambda j: (-j["d"], j["s"], j["id"]))
    jobs, ids, keys, urls = [], set(), {}, set()
    for job in candidates:
        key, url = identity(job), job["u"]
        if job["id"] in ids or (key in keys and keys[key] != job["s"]) or url in urls:
            continue
        jobs.append(job)
        ids.add(job["id"])
        keys[key] = job["s"]
        urls.add(url)
    return {
        "schema_version": 1, "status": "ok", "updated": now,
        "count": len(jobs), "in_lebanon": 0, "in_gulf": 0,
        "sources": dict(Counter(j["s"] for j in jobs)), "jobs": jobs,
        "scan": stats,
    }


def scan(fetch=fetch_json, pause=time.sleep, max_pages=3, now=None, himalayas_pages=3, sources=SOURCES):
    """Fail closed on any provider failure; do not overwrite a good snapshot."""
    data = {}
    for name in sources:
        try:
            if name == "Jobicy":
                data[name] = collect_jobicy(fetch, pause, max_pages)
            elif name == "Remotive":
                data[name] = collect_remotive(fetch)
            elif name == "Himalayas":
                data[name] = collect_himalayas(fetch, pause, himalayas_pages)
            else:
                raise IngestionError("Unknown source")
        except (IngestionError, KeyError, TypeError) as exc:
            raise IngestionError(f"{name}: {exc}") from exc
    for source, rows in data.items():
        required = {
            "Jobicy": {"id", "url", "jobTitle", "jobGeo"},
            "Remotive": {"id", "url", "title", "candidate_required_location"},
            "Himalayas": {"guid", "applicationLink", "title", "locationRestrictions", "timezoneRestrictions"},
        }[source]
        if rows and not any(isinstance(row, dict) and required <= row.keys() for row in rows):
            raise IngestionError(f"{source}: unrecognized listing schema")
    return build_feed(data, int(time.time()) if now is None else now)


def atomic_write(feed, output):
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile("w", dir=output.parent, delete=False, encoding="utf-8") as temp:
            temp_name = temp.name
            json.dump(feed, temp, ensure_ascii=False, indent=2, allow_nan=False)
            temp.write("\n")
        os.replace(temp_name, output)
        temp_name = None
    finally:
        if temp_name is not None:
            Path(temp_name).unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "jobs.json")
    parser.add_argument("--jobicy-pages", type=int, choices=range(1, 6), default=3)
    parser.add_argument("--himalayas-pages", type=int, choices=range(1, 6), default=3)
    parser.add_argument("--source", action="append", choices=SOURCES,
                        help="Scan selected provider(s), only with --dry-run or a separate --output")
    parser.add_argument("--dry-run", action="store_true", help="Fetch and report without writing a file")
    args = parser.parse_args(argv)
    if args.source and not args.dry_run and args.output.resolve() == (ROOT / "jobs.json").resolve():
        parser.error("Partial-source scans require --dry-run or a separate --output")
    try:
        feed = scan(max_pages=args.jobicy_pages, himalayas_pages=args.himalayas_pages,
                    sources=tuple(dict.fromkeys(args.source)) if args.source else SOURCES)
        if not args.dry_run:
            atomic_write(feed, args.output)
        print(json.dumps({k: v for k, v in feed.items() if k != "jobs"}, indent=2))
    except (IngestionError, OSError) as exc:
        print(f"Scan failed; previous feed preserved: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
