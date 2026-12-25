"""PostgreSQL repository. Each operation opens a short, transaction-scoped connection."""
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import secrets
import time
from uuid import uuid4

from .feed import FeedError, TTL


class QuotaExceeded(Exception):
    pass


def token_digest(token):
    return sha256(token.encode("ascii")).hexdigest()


class PostgresRepository:
    def __init__(self, settings):
        self.settings = settings

    @contextmanager
    def connect(self):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(self.settings.database_url, connect_timeout=5, row_factory=dict_row) as conn:
            yield conn

    def migrate(self):
        path = Path(__file__).parent / "migrations"
        with self.connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(73410920)")
            conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
            for file in sorted(path.glob("*.sql")):
                if conn.execute("SELECT 1 FROM schema_migrations WHERE version=%s", (file.name,)).fetchone():
                    continue
                # These migration files contain trusted, static SQL only.
                conn.execute(file.read_text(), prepare=False)
                conn.execute("INSERT INTO schema_migrations(version) VALUES (%s)", (file.name,))

    def ready(self):
        with self.connect() as conn:
            return conn.execute("SELECT to_regclass('public.jobs') IS NOT NULL AS ready").fetchone()["ready"]

    def create_account(self):
        account_id, token = uuid4(), "hb_" + secrets.token_urlsafe(32)
        with self.connect() as conn:
            conn.execute("INSERT INTO accounts(id, token_hash) VALUES (%s,%s)", (account_id, token_digest(token)))
        return str(account_id), token

    def account_for_token(self, digest):
        with self.connect() as conn:
            row = conn.execute("SELECT id FROM accounts WHERE token_hash=%s", (digest,)).fetchone()
            return str(row["id"]) if row else None

    def get_profile(self, account_id):
        with self.connect() as conn:
            row = conn.execute("SELECT facts FROM profiles WHERE account_id=%s", (account_id,)).fetchone()
            return row["facts"] if row else []

    def put_profile(self, account_id, facts):
        from psycopg.types.json import Jsonb
        with self.connect() as conn:
            conn.execute("""INSERT INTO profiles(account_id, facts) VALUES (%s,%s)
                ON CONFLICT(account_id) DO UPDATE SET facts=EXCLUDED.facts, updated_at=now()""",
                (account_id, Jsonb(facts)))

    def delete_profile(self, account_id):
        with self.connect() as conn:
            conn.execute("DELETE FROM profiles WHERE account_id=%s", (account_id,))

    def delete_account(self, account_id):
        with self.connect() as conn:
            conn.execute("DELETE FROM accounts WHERE id=%s", (account_id,))

    def replace_feed(self, updated, jobs):
        """Atomic replacement. Lock concurrent importers and reject rollback of freshness."""
        from psycopg.types.json import Jsonb
        with self.connect() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(73410921)")
            state = conn.execute("SELECT updated FROM feed_state WHERE singleton=true").fetchone()
            if state and updated < state["updated"]:
                raise FeedError("Refusing to replace a newer snapshot")
            conn.execute("DELETE FROM jobs")
            with conn.cursor() as cur:
                cur.executemany("""INSERT INTO jobs(id,title,company,field,source,published_at,expires_at,payload)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
                    [(j["id"], j["t"], j["c"], j["f"], j["s"], j["d"], j["expires_at"], Jsonb(j)) for j in jobs])
            conn.execute("""INSERT INTO feed_state(singleton,updated) VALUES(true,%s)
                ON CONFLICT(singleton) DO UPDATE SET updated=EXCLUDED.updated""", (updated,))

    def list_jobs(self, q="", field="", source="", limit=30, offset=0, now=None):
        now = int(time.time()) if now is None else now
        where = ["expires_at > %s", "EXISTS (SELECT 1 FROM feed_state WHERE singleton AND updated > %s)"]
        args = [now, now - TTL]
        if q:
            # Search literal text (not SQL wildcards) and use only bound parameters.
            where.append("position(lower(%s) in lower(title || ' ' || company || ' ' || field)) > 0")
            args.append(q)
        if field:
            where.append("field=%s")
            args.append(field)
        if source:
            where.append("source=%s")
            args.append(source)
        clause = " AND ".join(where)
        with self.connect() as conn:
            total = conn.execute("SELECT count(*) AS n FROM jobs WHERE " + clause, args).fetchone()["n"]
            rows = conn.execute("SELECT payload FROM jobs WHERE " + clause +
                                " ORDER BY published_at DESC,id LIMIT %s OFFSET %s", [*args, limit, offset]).fetchall()
            return {"total": total, "limit": limit, "offset": offset, "jobs": [r["payload"] for r in rows]}

    def get_job(self, job_id, now=None):
        now = int(time.time()) if now is None else now
        with self.connect() as conn:
            row = conn.execute("""SELECT payload FROM jobs WHERE id=%s AND expires_at>%s
                AND EXISTS (SELECT 1 FROM feed_state WHERE singleton AND updated>%s)""",
                (job_id, now, now - TTL)).fetchone()
            return row["payload"] if row else None

    def reserve_ai_attempt(self, account_id, day=None):
        """Both counters reserve in one transaction; failed API attempts count too."""
        day = day or datetime.now(timezone.utc).date()
        with self.connect() as conn:
            global_row = conn.execute("""INSERT INTO ai_global_usage(day,attempts) VALUES(%s,1)
                ON CONFLICT(day) DO UPDATE SET attempts=ai_global_usage.attempts+1
                WHERE ai_global_usage.attempts < %s RETURNING attempts""",
                (day, self.settings.global_ai_daily_limit)).fetchone()
            if not global_row:
                raise QuotaExceeded
            account_row = conn.execute("""INSERT INTO ai_usage(account_id,day,attempts) VALUES(%s,%s,1)
                ON CONFLICT(account_id,day) DO UPDATE SET attempts=ai_usage.attempts+1
                WHERE ai_usage.attempts < %s RETURNING attempts""",
                (account_id, day, self.settings.account_ai_daily_limit)).fetchone()
            if not account_row:
                # The context manager rolls back the global reservation as well.
                raise QuotaExceeded
            return self.settings.account_ai_daily_limit - account_row["attempts"]
