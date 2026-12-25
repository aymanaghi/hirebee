# HireBee — Phase 2 backend

A private, candidate-side workspace built on PostgreSQL, FastAPI and the OpenAI
Responses API. The existing public GitHub Pages design, job board and ingestion
script are unchanged. This backend builds on the merged Phase 1 coverage update.

## Start locally (Docker + Compose)

From the repository root, after checking out this branch:

```bash
cp .env.example .env
chmod 600 .env
python3 -c 'import secrets; print(secrets.token_hex(24))'
```

Open `.env` in your editor. Set `POSTGRES_PASSWORD` to the generated value.
Set `OPENAI_API_KEY` to your own platform API key if you want to enable AI;
leave it empty to use the database and document tools without making any AI calls.
Create a key in the [OpenAI Platform](https://platform.openai.com/api-keys).
API billing is separate from ChatGPT subscriptions. Keep both secrets local:
never commit them, put them in the static site, or paste them into GitHub issues.

```bash
docker compose up -d --build
docker compose ps
curl --fail http://127.0.0.1:8080/readyz
```

PostgreSQL is on the private Compose network; the API binds to the host loopback
only. SQL migrations run automatically on startup. If needed, inspect
`docker compose logs api` and `docker compose logs db`.

### Import the existing feed

Phase 1 must supply a successful, fresh version-1 `jobs.json` snapshot.
Run the existing ingestion script from the repository root when a refresh is needed:

```bash
python3 scripts/ingest_jobs.py
docker compose exec -T api python -m hirebee_api.cli import-feed --file - < jobs.json
```

You can import the latest committed main-branch snapshot instead (if it is less
than 48 hours old):

```bash
git fetch origin
git show origin/main:jobs.json | docker compose exec -T api python -m hirebee_api.cli import-feed --file -
```

The importer checks schema, source-supported remote eligibility, HTTPS URLs,
duplicates, counts and freshness before performing an atomic replacement;
expired listings are filtered and older snapshots cannot roll back newer data.
The API won't serve expired records or stale snapshots. A successful empty feed
is valid. Import is manual in this release; the source scan stays separate.
Eligibility is reported by the provider, not a guarantee of employer authorization.

### Open your private workspace

```bash
docker compose exec api python -m hirebee_api.cli create-account
```

Store the displayed `hb_...` candidate token somewhere private. It is not your
OpenAI key. Only its SHA-256 digest is stored; the token is displayed once.
Open [http://127.0.0.1:8080](http://127.0.0.1:8080) and sign in with that token.

1. Select an imported current job.
2. Extract a local PDF (up to 12 pages), DOCX, or UTF-8 TXT CV (2 MB maximum).
   Extraction does not call OpenAI or retain the uploaded document as an
   application record. Framework/parser temporary processing may occur.
3. Review, redact and save 1–30 true experience facts, one per line (maximum
   400 characters each). Only saved facts are used by AI, not unsaved edits.
4. Open the source listing and paste its actual description into the workspace.
5. Explicitly consent to each AI request, then choose **Review match** or
   **Draft CV & cover letter**. References F01, F02, etc. correspond to the
   order of the saved facts. Check every claim and edit the draft before sending
   anything to an employer. No automatic application or hiring score.

The API does not fetch job descriptions from arbitrary URLs, submit
applications, create CV claims from job requirements or independently verify
qualifications. The public website remains available without private tokens.

### API reference

Interactive API documentation: [http://127.0.0.1:8080/docs](http://127.0.0.1:8080/docs).
Private endpoints use `Authorization: Bearer <candidate-token>`.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | /healthz | Liveness |
| GET | /readyz | Database and AI configuration readiness |
| GET | /v1/jobs | Current jobs, with search, source, field and pagination |
| GET | /v1/jobs/{id} | Current job details |
| GET / PUT / DELETE | /v1/me/profile | Read, save or erase reviewed facts |
| POST | /v1/cv/extract | Local multipart file extraction |
| POST | /v1/ai/match | Evidence-linked requirements review |
| POST | /v1/ai/tailor | Evidence-linked CV/cover letter draft |
| DELETE | /v1/me | Delete account, facts and account-specific quota history |

Example AI payload (job ID must come from the current imported feed):

```json
{
  "job_id": "replace-with-current-job-id",
  "job_description": "Paste the actual job requirements from the employer here.",
  "consent_to_openai": true
}
```

## AI costs and privacy

- Default model: `gpt-6-luna`; configurable with `OPENAI_MODEL`. Use a model
  available to your API project that supports Structured Outputs and low
  reasoning effort. See [model documentation](https://developers.openai.com/api/docs/models).
- Uses the [Responses API](https://developers.openai.com/api/docs/guides/text)
  and [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs);
  every evidence reference is checked against the candidate's saved facts.
  Reference validity does **not** prove the generated statement is accurate.
- Default daily attempt limits: 5 per account, 100 globally (UTC day). Both
  counters reserve transactionally before calling OpenAI, including failed
  attempts. Max 2,200 output tokens, 35-second provider timeout, no SDK retries.
  These are application-level controls, not exact spend ceilings. Configure
  [project usage limits/alerts](https://platform.openai.com/settings/organization/limits)
  independently.
- Requests use `store=False`; this opts out of Responses API storage, not
  necessarily all provider retention. Read the
  [API data controls](https://developers.openai.com/api/docs/guides/your-data).
  Never send sensitive personal data, IDs, contacts or unnecessary identifiers.
- Reviewed facts live in your PostgreSQL volume; raw CV text and AI drafts
  are not stored by the application. Browser sessions keep the token in memory
  only. Account deletion removes the account and facts from the active database
  and revokes the token; global usage counters and any independent backups or
  provider retention are not erased by this route.
- PostgreSQL contains personal information and is not end-to-end encrypted.
  Protect the machine and volume. Do not publish, expose or commit data dumps.

## Tests

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
PYTHONPATH=backend python -m unittest discover -s backend/tests -v
node --check backend/hirebee_api/static/workspace.js
```

Tests mock the AI provider; they do not need an API key or incur charges.
The PostgreSQL integration test runs only when `HIREBEE_TEST_POSTGRES=1` and
the usual libpq environment variables point to a **disposable test database**.
It replaces the job table and must never be run against your real data.
The GitHub Actions backend workflow creates a separate test database
automatically.

## Operations and next steps

`docker compose down` stops containers but keeps the database volume.
Do **not** use `docker compose down -v` unless you intend to delete the database.
Changing the password in `.env` does not automatically rotate a password in
an already-initialized PostgreSQL volume.

This is a local, invite-only development foundation, not a public production
service. Before exposing it: add HTTPS, durable account authentication and
recovery, per-client request/rate/body limits at a reverse proxy, isolated
resource limits or sandboxed document processing, security review, secret
management, database backups and retention policies, monitoring, and a
production privacy/consent process. Initial tokens cannot be recovered; an
admin can issue a new account. No public signup, payments, scheduled database
sync, production deployment, or Telegram integration is included yet.
