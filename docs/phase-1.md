# HireBee Phase 1 — job discovery

## Scope and audit

The original static website expects `jobs.json`; none existed on main when this phase started.
The bot/Mini App and its database are separate and have not been inspected. The current task
implements a small, dependency-free server-side ingestion worker and public snapshot contract
rather than inventing a second bot, deploying a database, or adding OpenAI billing.

| Finding | Phase 1 response |
| --- | --- |
| Missing job feed | Versioned empty initial snapshot plus three real-source adapters |
| "Remote" could be mistaken for eligibility in Lebanon | Conservative source metadata allowlist; ambiguous locations omitted |
| Failed fetch and no matches looked alike | Separate loading, unscanned, empty, expired, failed, and filtered-empty states |
| Source content used in markup | Strict URL scheme/host checks at ingestion, HTML escaping, counts computed from validated records |
| No bot mapping for newly ingested IDs | Job links work directly; per-job tailoring remains off until the bot understands the IDs |
| Public site warned users about unfinished config | Setup reminders are maintainer-only via `?setup=1`; contact link fallback |
| Sample jobs could be mistaken for current listings | The hero phone mockup is clearly labeled as a concept; no fixture jobs in public snapshot |
| No end-to-end paid service verification | Existing checkout and legal files preserved, paid plans labeled planned on homepage. Verify actual bot, refunds, payment callbacks and privacy before accepting payments. |

## Run locally (Python 3.10+ and Node.js 18+)

From the repository root:

```bash
python -m unittest discover -s tests -v
node --test tests/jobs.test.cjs
python scripts/ingest_jobs.py --dry-run
python scripts/ingest_jobs.py
python -m http.server 8000
```

Open http://localhost:8000/jobs.html. The CLI writes `jobs.json` atomically only
after all enabled sources return a successful response. A timeout, rate limit or malformed
response fails the scan and leaves the previous file intact. Check the command's
exit status and scan counts before publishing. A legitimate zero-match scan is valid.
Use `--output /tmp/hirebee-jobs.json` to generate a review copy outside the checkout.
The scan uses a bounded recent sample (up to three targeted Jobicy pages of 100, 200 Remotive
listings and three Himalayas pages), not a comprehensive global inventory. `--jobicy-pages 1` reduces requests
during a manual smoke test. Do not repeatedly poll upstream APIs.

## Sources and eligibility

- [Jobicy public API](https://jobicy.com/jobs-rss-feed): preserve the Jobicy listing
  URL and credit the board. Follow its cursor protocol and use at most one request per
  second. The public feed has a limited publication window and delay.
- [Remotive public API / terms](https://remotive.com/remote-jobs/api) and
  [response fields](https://github.com/remotive-com/remote-jobs-api): preserve the
  Remotive listing URL and attribution, respect its delayed public feed and request
  limits (recommended maximum four calls per day). Never require a signup or payment
  to view a Remotive listing. Do not syndicate these results to third-party job boards.

Only exact provider-reported worldwide/anywhere/global or Lebanon locations qualify for Jobicy and Remotive. For Himalayas, the Lebanon-country query is independently checked against the listed countries and the standard UTC+2 offset.
The collector rejects obvious conflicting restriction/fee phrases, unsafe URLs and
invalid or expired dates. EMEA, Europe, Middle East, unspecified "remote", and other
ambiguous locations are excluded. This creates false negatives by design: it is
not employer verification, does not cover every legal or timezone restriction and
does not guarantee a job is still open or legitimate. Applicants must read the linked
posting. The public site displays source-reported eligibility, not a verified badge.
No vacancy fees or salaries are inferred. All three adapters are remote-only; local and
Gulf jobs are reserved in the contract for future approved sources.

- [Himalayas API](https://himalayas.app/api): use its Lebanon-country search, check explicit location restrictions and timezone metadata; use the applicationLink unchanged and visibly link the Himalayas source. Respect limits and expiry; only display on HireBee's own site. Do not syndicate, provide third-party feeds, or add Google Jobs structured data from these listings.

Jobicy now requests `geo=anywhere` instead of spending the page budget on unrestricted global browsing. Himalayas queries `country=LB`. Rejection counts in `scan` distinguish geography, date, expiry, link and description checks; they are first-failure counts, not a comprehensive classification.

To diagnose one provider without repeating calls to the others, run `python scripts/ingest_jobs.py --source Jobicy --dry-run` or `python scripts/ingest_jobs.py --source Himalayas --dry-run`. A partial scan may be exported to a separate file with `--output`, but cannot overwrite the normal public snapshot.

## Snapshot contract (schema_version = 1)

Top-level fields: `schema_version`, `status` (ok/not_scanned), `updated` (Unix
seconds or null for the initial snapshot), `count`, `in_lebanon`, `in_gulf`,
`sources` (counts), `jobs`, and optional `scan` (received/accepted per source).

Each job contains the existing compact fields:
`id` (stable hash of provider + ID), `t` (title), `c` (company),
`l` (location from source), `f` (field), `u` (source listing URL),
`s` (source), `d` (publication timestamp), `r`/`lb`/`g` (mutually exclusive
remote/local/Gulf flags). Added fields: `eligibility` (worldwide/lebanon for remote),
`checked_at`, `expires_at`, optional `source_url`, `employment_type` and `salary`, and
`tailor_ready` (false until the Telegram bot implements the new ID mapping).

A full successful scan replaces the snapshot; source-removed listings are no longer
shown if absent from the sample. Jobicy listings age out after seven days;
Remotive and Himalayas listings age out after fourteen days. Provider expiry, when supplied, takes
precedence over the cap. The browser hides expired listings and snapshots older than
48 hours. This is a conservative freshness policy, not live verification of closure.
Only metadata needed for discovery is published; full job descriptions and candidate
data do not enter the public feed. Treat this JSON as the website's internal display
snapshot, not a third-party syndication feed.

## Publish and refresh

After reviewing/merging the PR, run the CLI on a machine with access to all three APIs.
Inspect the generated `jobs.json`, then commit and push that file to main normally.
GitHub Pages continues to serve the original static site. No API credentials are
needed for public scans. Do not commit any private keys or candidate data.

The **HireBee tests** workflow performs deterministic offline checks. The **Refresh
jobs** workflow can be run manually with publish unchecked: it produces a downloadable
`jobs-snapshot` artifact for inspection; the repo and Pages are unchanged.

For opt-in automatic publication:

1. Disable any other jobs.json producer (especially the legacy bot) so there is one writer.
2. Create a fine-grained GitHub token restricted to this repository with Contents read/write.
   Store it as the Actions secret `HIREBEE_PUBLISH_TOKEN` (never in source code or chat).
3. Set the Actions repository variable `HIREBEE_PUBLISH_JOBS` to `true`.
4. Run Refresh jobs on main with publish checked; inspect the run, commit, and live Pages
   feed before relying on the twice-daily schedule (06:17 and 18:17 UTC).
   Avoid additional manual runs that exceed Remotive's recommended daily limit.
5. Turn the variable off to disable scheduled refresh/publication.

GitHub Pages branch builds are not triggered by a workflow push using its default
GITHUB_TOKEN; see [GitHub's Pages documentation](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site).
The explicit publishing token enables a normal Pages-triggering commit. Publication
only stages `jobs.json`; a concurrent change to main makes the non-force push fail
safely. Nothing enables or changes repository secrets, permissions or production
deployment as part of this PR.

## Next phase

Once the first live scan is reviewed, add source-native job status checks, a durable
private database and authenticated API, moderation/reporting, additional authorized
sources, and Telegram bot ID mapping. Add OpenAI server-side for user-approved CV
assistance and matching only after the actual backend has privacy/deletion, quota,
authentication and cost controls.
