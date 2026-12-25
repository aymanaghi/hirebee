"""Offline regression tests: all listing data below is explicitly fictional."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import ingest_jobs as ingest

NOW = 1_798_000_000


def jobicy(**overrides):
    data = {
        "id": 10, "jobTitle": "Fixture QA Engineer", "companyName": "Fixture Company",
        "url": "https://jobicy.com/jobs/fixture-qa", "jobGeo": "Anywhere",
        "jobIndustry": ["Engineering"], "pubDate": NOW - 3600,
        "expiryDate": NOW + 10000, "jobDescription": "<p>Example job description</p>",
        "jobType": ["Full-Time"], "salaryMin": 1000, "salaryMax": 2000,
        "salaryCurrency": "USD", "salaryPeriod": "monthly",
    }
    data.update(overrides)
    return data


def remotive(**overrides):
    data = {
        "id": 20, "title": "Fixture Designer", "company_name": "Fixture Company",
        "url": "https://remotive.com/remote-jobs/design/fixture-designer",
        "candidate_required_location": "Lebanon", "category": "Design",
        "publication_date": NOW - 7200, "description": "<p>Example job</p>",
        "job_type": "part_time", "salary": "",
    }
    data.update(overrides)
    return data


def himalayas(**overrides):
    data = {
        "guid": "https://himalayas.app/companies/fixture/jobs/engineer",
        "applicationLink": "https://example.com/apply/fixture-engineer",
        "title": "Fixture Platform Engineer", "companyName": "Fixture Company",
        "locationRestrictions": [], "timezoneRestrictions": [], "categories": ["Engineering"],
        "pubDate": NOW - 3600, "expiryDate": NOW + 10000,
        "description": "<p>Example job description</p>", "employmentType": "Full Time",
        "minSalary": 40000, "maxSalary": 50000, "currency": "USD", "salaryPeriod": "annual",
    }
    data.update(overrides)
    return data


class NormalizationTests(unittest.TestCase):
    def test_jobicy(self):
        item = ingest.normalize(jobicy(), "Jobicy", NOW)
        self.assertEqual(item["eligibility"], "worldwide")
        self.assertEqual(item["salary"], "USD 1,000 – 2,000 / monthly")
        self.assertEqual(item["expires_at"], NOW + 10000)
        self.assertFalse(item["tailor_ready"])
        self.assertEqual(item["id"], ingest.normalize(jobicy(), "Jobicy", NOW + 100)["id"])

    def test_remotive(self):
        item = ingest.normalize(remotive(), "Remotive", NOW)
        self.assertEqual(item["eligibility"], "lebanon")
        self.assertEqual(item["employment_type"], "part time")
        self.assertNotIn("salary", item)

    def test_ambiguous_location_is_not_assumed_eligible(self):
        for geo in ("Remote", "EMEA", "Middle East", "Europe", "Worldwide except Lebanon", "US only", ""):
            with self.subTest(geo=geo):
                self.assertIsNone(ingest.normalize(jobicy(jobGeo=geo), "Jobicy", NOW))

    def test_blocks_obvious_conflicts_and_fee_requests(self):
        for description in ("<p>US only</p>", "Applicants must be based in Canada", "Worldwide except Lebanon", "Pay an application fee"):
            with self.subTest(description=description):
                self.assertIsNone(ingest.normalize(jobicy(jobDescription=description), "Jobicy", NOW))

    def test_expired_old_future_and_malformed_dates(self):
        for data in (jobicy(expiryDate=NOW), jobicy(pubDate=NOW - 8*ingest.DAY),
                     jobicy(pubDate=NOW+1), jobicy(pubDate="bogus"), jobicy(expiryDate="bogus")):
            self.assertIsNone(ingest.normalize(data, "Jobicy", NOW))

    def test_url_safety(self):
        for url in ("javascript:alert(1)", "https://evil.example/123", "http://jobicy.com/jobs/1",
                    "https://jobicy.com@evil.example/1", "https://jobicy.com:8888/jobs/1",
                    "https://jobicy.com\\evil.example/a"):
            self.assertIsNone(ingest.normalize(jobicy(url=url), "Jobicy", NOW))

    def test_clean_and_compensation(self):
        item = ingest.normalize(jobicy(jobTitle="<b>QA &amp; testing</b>", salaryCurrency=None), "Jobicy", NOW)
        self.assertEqual(item["t"], "QA & testing")
        self.assertNotIn("salary", item)

    def test_himalayas_country_and_timezone(self):
        item = ingest.normalize(himalayas(), "Himalayas", NOW)
        self.assertEqual(item["eligibility"], "worldwide")
        self.assertEqual(item["source_url"], himalayas()["guid"])
        self.assertEqual(item["u"], himalayas()["applicationLink"])
        self.assertEqual(item["salary"], "USD 40,000 – 50,000 / annual")
        for locations, zones in ((["Lebanon", "Germany"], [2]), ([], ["UTC+02:00"])):
            job = ingest.normalize(himalayas(locationRestrictions=locations, timezoneRestrictions=zones), "Himalayas", NOW)
            self.assertEqual(job["eligibility"], "lebanon")

    def test_himalayas_rejects_unknown_country_timezone_and_link(self):
        for row in (himalayas(locationRestrictions=["United States"]), himalayas(timezoneRestrictions=[-5]),
                    himalayas(locationRestrictions=None), himalayas(timezoneRestrictions=None),
                    himalayas(applicationLink="javascript:alert(1)")):
            self.assertIsNone(ingest.normalize(row, "Himalayas", NOW))

    def test_lebanon_requirement_and_no_application_fee_are_not_contradictions(self):
        self.assertIsNotNone(ingest.normalize(jobicy(jobDescription="Candidates must be based in Lebanon. No application fee."), "Jobicy", NOW))

    def test_iso_timestamp(self):
        self.assertEqual(ingest.parse_date("2026-01-01T00:00:00Z"),
                         ingest.parse_date("2026-01-01T02:00:00+02:00"))


class ScanTests(unittest.TestCase):
    def test_two_sources_counts_and_dedup(self):
        duplicate = remotive(title="Fixture QA Engineer", candidate_required_location="Worldwide")
        feed = ingest.build_feed({"Jobicy": [jobicy(), jobicy(), jobicy(jobGeo="US")],
                                  "Remotive": [remotive(id=21), duplicate]}, NOW)
        self.assertEqual(feed["count"], 2)
        self.assertEqual(feed["sources"], {"Jobicy": 1, "Remotive": 1})
        self.assertEqual(feed["in_lebanon"], 0)  # remote, not local
        self.assertEqual(feed["scan"]["Jobicy"]["received"], 3)
        self.assertEqual(feed["jobs"][0]["d"], NOW-3600)

    def test_empty_success(self):
        feed = ingest.build_feed({"Jobicy": [], "Remotive": []}, NOW)
        self.assertEqual(feed["status"], "ok")
        self.assertEqual(feed["count"], 0)

    def test_cursor_walk_and_pacing(self):
        urls, delays = [], []
        def fetch(url):
            urls.append(url)
            if len(urls) == 1:
                return {"jobs": [jobicy()], "hasMore": True, "nextCursor": "abc /?"}
            if len(urls) == 2:
                return {"jobs": [], "hasMore": False, "nextCursor": None}
            return {"jobs": [remotive()]}
        feed = ingest.scan(fetch=fetch, pause=delays.append, now=NOW, sources=("Jobicy", "Remotive"))
        self.assertEqual(feed["count"], 2)
        self.assertEqual(delays, [1.1])
        self.assertIn("geo=anywhere", urls[0])
        self.assertIn("geo=anywhere", urls[1])
        self.assertIn("cursor=abc+%2F%3F", urls[1])
        self.assertEqual(urls[2], ingest.REMOTIVE + "?limit=200")

    def test_himalayas_targeted_page_walk_and_rejection_diagnostics(self):
        urls, delays = [], []
        def fetch(url):
            urls.append(url)
            if len(urls) == 1:
                return {"jobs": [himalayas(), himalayas(guid="unknown", locationRestrictions=["Canada"])]}
            return {"jobs": []}
        feed = ingest.scan(fetch=fetch, pause=delays.append, now=NOW, sources=("Himalayas",))
        self.assertEqual(feed["count"], 1)
        self.assertEqual(feed["scan"]["Himalayas"]["rejected"], {"location_not_confirmed": 1})
        self.assertIn("country=LB", urls[0])
        self.assertIn("page=2", urls[1])
        self.assertEqual(delays, [2])

    def test_rejection_reasons_tally(self):
        feed = ingest.build_feed({"Jobicy": [jobicy(), jobicy(jobGeo="US"), jobicy(expiryDate=NOW)]}, NOW)
        self.assertEqual(feed["scan"]["Jobicy"]["rejected"], {"location_not_confirmed": 1, "expired": 1})

    def test_cursor_cap(self):
        urls = []
        def fetch(url):
            urls.append(url)
            return {"jobs": [], "nextCursor": str(len(urls))}
        ingest.collect_jobicy(fetch=fetch, pause=lambda _: None, max_pages=2)
        self.assertEqual(len(urls), 2)

    def test_cursor_failure(self):
        for page in ({"jobs": [], "hasMore": True}, {"jobs": [], "nextCursor": "same"}):
            with self.assertRaises(ingest.IngestionError):
                ingest.collect_jobicy(fetch=lambda _: page, pause=lambda _: None, max_pages=3)

    def test_changed_provider_schema_fails_closed(self):
        def fetch(url):
            return {"jobs": [{"unexpected": "field"}]} if url.startswith(ingest.JOBICY) else {"jobs": []}
        with self.assertRaises(ingest.IngestionError):
            ingest.scan(fetch=fetch, pause=lambda _: None, now=NOW)

    def test_different_listings_at_same_company_preserved_within_source(self):
        second = jobicy(id=11, url="https://jobicy.com/jobs/fixture-qa-2")
        feed = ingest.build_feed({"Jobicy": [jobicy(), second]}, NOW)
        self.assertEqual(feed["count"], 2)

    def test_upstream_failure_preserves_file(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "jobs.json"
            output.write_text("previous good feed")
            with patch.object(ingest, "scan", side_effect=ingest.IngestionError("upstream unavailable")):
                self.assertEqual(ingest.main(["--output", str(output)]), 1)
            self.assertEqual(output.read_text(), "previous good feed")

    def test_atomic_export_and_dry_run(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "jobs.json"
            feed = ingest.build_feed({"Jobicy": [jobicy()]}, NOW)
            with patch.object(ingest, "scan", return_value=feed):
                self.assertEqual(ingest.main(["--dry-run", "--output", str(output)]), 0)
                self.assertFalse(output.exists())
                self.assertEqual(ingest.main(["--output", str(output)]), 0)
            self.assertEqual(json.loads(output.read_text()), feed)
            self.assertEqual(list(Path(folder).iterdir()), [output])


if __name__ == "__main__":
    unittest.main()
