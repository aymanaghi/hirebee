"""Validate the public Phase 1 snapshot before importing it into PostgreSQL."""
import json
import re
import time
from urllib.parse import urlsplit

TTL = 48 * 3600
MAX_FEED_BYTES = 16 * 1024 * 1024
MAX_JOBS = 5000
ID = re.compile(r"[A-Za-z0-9_-]{1,60}\Z")


class FeedError(ValueError):
    pass


def https_url(value):
    if not isinstance(value, str) or not value or len(value) > 2048 or "\\" in value or any(c.isspace() for c in value):
        return False
    try:
        parts = urlsplit(value)
        return bool(parts.scheme == "https" and parts.hostname and not parts.username
                    and not parts.password and parts.port in (None, 443))
    except ValueError:
        return False


def integer(value):
    return type(value) is int


def validate_snapshot(data, now=None):
    """Return timestamp and whitelisted current records; malformed data fails closed."""
    now = int(time.time()) if now is None else now
    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("status") != "ok":
        raise FeedError("A successful Phase 1 version-1 snapshot is required")
    updated, raw = data.get("updated"), data.get("jobs")
    if not integer(updated) or updated <= 0 or updated > now + 60 or now - updated >= TTL:
        raise FeedError("Snapshot timestamp is invalid or stale")
    if not isinstance(raw, list) or len(raw) > MAX_JOBS or not integer(data.get("count")) or data["count"] != len(raw):
        raise FeedError("Snapshot job count is invalid")
    seen, jobs = set(), []
    for job in raw:
        if not isinstance(job, dict):
            raise FeedError("Invalid job record")
        job_id = job.get("id")
        if not isinstance(job_id, str) or not ID.fullmatch(job_id) or job_id in seen:
            raise FeedError("Invalid or duplicate job ID")
        seen.add(job_id)
        for key in ("t", "c", "l", "f", "s"):
            if not isinstance(job.get(key), str) or not job[key].strip() or len(job[key]) > 500:
                raise FeedError(f"Invalid listing field: {key}")
        for key in ("u", "source_url"):
            if key == "source_url" and key not in job:
                continue
            if not https_url(job.get(key)):
                raise FeedError("Invalid listing URL")
        published, expiry, checked = job.get("d"), job.get("expires_at"), job.get("checked_at")
        if (not all(integer(x) for x in (published, expiry, checked)) or published <= 0
                or published > updated or checked != updated or expiry <= checked or expiry > updated + TTL):
            raise FeedError("Invalid job timestamps")
        flags = [job.get(k) for k in ("r", "lb", "g")]
        if not all(type(x) is bool for x in flags) or sum(flags) != 1:
            raise FeedError("Invalid job location flags")
        if job["r"] and job.get("eligibility") not in ("worldwide", "lebanon"):
            raise FeedError("Remote eligibility is not source-supported")
        if expiry <= now:
            continue
        keys = ("id", "t", "c", "l", "f", "s", "u", "source_url", "d", "expires_at", "checked_at",
                "r", "lb", "g", "eligibility", "employment_type", "salary")
        record = {k: job[k] for k in keys if k in job}
        for key in ("employment_type", "salary", "eligibility"):
            if key in record and (not isinstance(record[key], str) or len(record[key]) > 500):
                raise FeedError("Invalid optional listing field")
        jobs.append(record)
    return updated, jobs


def load_snapshot(stream, now=None):
    raw = stream.read(MAX_FEED_BYTES + 1)
    if len(raw) > MAX_FEED_BYTES:
        raise FeedError("Snapshot exceeds size limit")
    try:
        data = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        raise FeedError("Snapshot is not valid JSON") from exc
    return validate_snapshot(data, now)
