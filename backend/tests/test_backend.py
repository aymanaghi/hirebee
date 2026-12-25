import io
import json
import time
import unittest
from unittest.mock import Mock
from pathlib import Path

from fastapi.testclient import TestClient

from hirebee_api.ai import OpenAIAssistant, InvalidAIOutput
from hirebee_api.config import Settings
from hirebee_api.db import QuotaExceeded, token_digest
from hirebee_api.feed import FeedError, TTL, validate_snapshot, load_snapshot
from hirebee_api.main import create_app
from hirebee_api.schemas import MatchDraft

NOW = int(time.time())
TOKEN_A = "hb_" + "a" * 43
TOKEN_B = "hb_" + "b" * 43
HEADERS = {"Authorization": f"Bearer {TOKEN_A}"}


def listing(now=NOW, **overrides):
    record = {"id": "test-job", "t": "Python Developer", "c": "Example Co", "l": "Worldwide",
              "f": "Engineering", "s": "Example Source", "u": "https://example.org/job", "d": now - 60,
              "checked_at": now, "expires_at": now + 3600, "r": True, "lb": False, "g": False,
              "eligibility": "worldwide"}
    return {**record, **overrides}


def snapshot(jobs=None, now=NOW):
    jobs = [listing(now)] if jobs is None else jobs
    return {"schema_version": 1, "status": "ok", "updated": now, "count": len(jobs), "jobs": jobs}


class FakeRepo:
    def __init__(self):
        self.accounts = {token_digest(TOKEN_A): "a", token_digest(TOKEN_B): "b"}
        self.facts = {}
        self.attempts = {}

    def ready(self):
        return True

    def account_for_token(self, digest):
        return self.accounts.get(digest)

    def get_profile(self, account_id):
        return self.facts.get(account_id, [])

    def put_profile(self, account_id, facts):
        self.facts[account_id] = facts

    def delete_profile(self, account_id):
        self.facts.pop(account_id, None)

    def delete_account(self, account_id):
        self.delete_profile(account_id)
        self.accounts = {k:v for k,v in self.accounts.items() if v != account_id}

    def get_job(self, job_id):
        return listing() if job_id == "test-job" else None

    def list_jobs(self, q, field, source, limit, offset):
        matches = [listing()] if not q or q.lower() in "python developer" else []
        return {"total": len(matches), "limit": limit, "offset": offset, "jobs": matches[offset:offset+limit]}

    def reserve_ai_attempt(self, account_id):
        count = self.attempts.get(account_id, 0)
        if count >= 2:
            raise QuotaExceeded
        self.attempts[account_id] = count + 1
        return 2 - count - 1


class FeedTests(unittest.TestCase):
    def test_valid(self):
        updated, records = load_snapshot(io.BytesIO(json.dumps(snapshot()).encode()), NOW)
        self.assertEqual(updated, NOW)
        self.assertEqual(records[0]["id"], "test-job")

    def test_invalid_feeds(self):
        cases = [
            {**snapshot(), "status": "not_scanned"},
            {**snapshot(), "schema_version": 2},
            {**snapshot(), "count": 99},
            snapshot(now=NOW-TTL),
            snapshot([listing(), listing()]),
            snapshot([listing(u="javascript:alert(1)")]),
            snapshot([listing(eligibility="unknown")]),
            snapshot([listing(r=True, lb=True)]),
            snapshot([listing(checked_at=NOW-1)]),
        ]
        for case in cases:
            with self.subTest(case=case):
                with self.assertRaises(FeedError):
                    validate_snapshot(case, NOW)

    def test_expired_records_and_untrusted_fields(self):
        checked = NOW - 120
        jobs = [listing(checked, expires_at=NOW-30),
                listing(checked, id="second", expires_at=NOW+30, private="not imported")]
        _, result = validate_snapshot(snapshot(jobs, checked), NOW)
        self.assertEqual(len(result), 1)
        self.assertNotIn("private", result[0])


class APITests(unittest.TestCase):
    def setUp(self):
        self.repo = FakeRepo()
        self.settings = Settings(account_ai_daily_limit=2)
        self.provider = Mock()
        self.provider.responses.parse.return_value.output_parsed = MatchDraft(
            summary="Review Python experience", matches=[{"requirement":"Python", "fact_ids":["F01"]}],
            unverified_requirements=["Time zone"], questions_to_ask=["What is the schedule?"])
        self.assistant = OpenAIAssistant(self.settings, self.provider)
        self.client = TestClient(create_app(self.settings, self.repo, self.assistant))
        self.body = {"job_id":"test-job", "job_description": "Python role developing remote automation services for clients.",
                     "consent_to_openai":True}

    def save(self):
        return self.client.put("/v1/me/profile", headers=HEADERS, json={"facts":["Built Python automation scripts."]})

    def test_health_and_workspace(self):
        self.assertEqual(self.client.get("/healthz").json(), {"status":"ok"})
        self.assertEqual(self.client.get("/readyz").status_code, 200)
        page = self.client.get("/")
        self.assertIn("Candidate workspace", page.text)
        self.assertEqual(page.headers["cache-control"], "no-store")
        self.assertEqual(self.client.get("/workspace-static/workspace.js").status_code, 200)

    def test_auth_and_profile_isolation(self):
        self.assertEqual(self.client.get("/v1/jobs").status_code, 401)
        self.assertEqual(self.client.get("/v1/jobs", headers={"Authorization":"Bearer invalid"}).status_code, 401)
        self.assertEqual(self.save().status_code, 200)
        self.assertEqual(self.client.get("/v1/me/profile", headers={"Authorization":f"Bearer {TOKEN_B}"}).json(), {"facts":[]})
        self.assertEqual(self.client.get("/v1/jobs?q=python", headers=HEADERS).json()["total"], 1)
        self.assertEqual(self.client.get("/v1/jobs/missing", headers=HEADERS).status_code, 404)
        self.assertEqual(self.client.delete("/v1/me/profile", headers=HEADERS).status_code, 204)
        self.assertEqual(self.client.get("/v1/me/profile", headers=HEADERS).json(), {"facts":[]})
        self.assertEqual(self.client.delete("/v1/me", headers=HEADERS).status_code, 204)
        self.assertEqual(self.client.get("/v1/me/profile", headers=HEADERS).status_code, 401)

    def test_consent_and_no_pii_echo(self):
        self.save()
        for value in (False, 1, "true", None):
            result = self.client.post("/v1/ai/match", headers=HEADERS, json={**self.body, "consent_to_openai":value})
            self.assertEqual(result.status_code, 422)
        result = self.client.post("/v1/ai/match", headers=HEADERS,
                                  json={**self.body, "job_description":"SECRET_PII"})
        self.assertEqual(result.status_code, 422)
        self.assertNotIn("SECRET_PII", result.text)
        self.provider.responses.parse.assert_not_called()
        self.assertEqual(self.repo.attempts, {})

    def test_ai_match_usage_and_grounding(self):
        self.save()
        result = self.client.post("/v1/ai/match", headers=HEADERS, json=self.body)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["review_required"])
        self.assertEqual(result.json()["remaining_today"], 1)
        kwargs = self.provider.responses.parse.call_args.kwargs
        self.assertFalse(kwargs["store"])
        self.assertEqual(kwargs["text_format"], MatchDraft)
        self.assertEqual(json.loads(kwargs["input"])["candidate_confirmed_facts"][0]["id"], "F01")
        result = self.client.post("/v1/ai/match", headers=HEADERS, json=self.body)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.client.post("/v1/ai/match", headers=HEADERS, json=self.body).status_code, 429)
        self.assertEqual(self.provider.responses.parse.call_count, 2)

    def test_ai_tailor(self):
        from hirebee_api.schemas import TailoredDraft
        self.save()
        evidence = {"text":"Built Python scripts.", "fact_ids":["F01"]}
        self.provider.responses.parse.return_value.output_parsed = TailoredDraft(
            headline=evidence, summary=evidence, bullets=[evidence],
            cover_letter_paragraphs=[evidence], unverified_requirements=[])
        result = self.client.post("/v1/ai/tailor", headers=HEADERS, json=self.body)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["draft"]["bullets"][0]["fact_ids"], ["F01"])
        self.assertEqual(self.provider.responses.parse.call_args.kwargs["text_format"], TailoredDraft)

    def test_invalid_ai_result(self):
        self.save()
        self.provider.responses.parse.return_value.output_parsed.matches[0].fact_ids = ["unknown"]
        result = self.client.post("/v1/ai/match", headers=HEADERS, json=self.body)
        self.assertEqual(result.status_code, 502)
        self.assertEqual(self.repo.attempts["a"], 1)

    def test_unavailable_or_missing_profile(self):
        self.assertEqual(self.client.post("/v1/ai/match", headers=HEADERS, json=self.body).status_code, 409)
        self.save()
        client = TestClient(create_app(self.settings, self.repo, OpenAIAssistant(self.settings)))
        self.assertEqual(client.post("/v1/ai/match", headers=HEADERS, json=self.body).status_code, 503)
        self.assertEqual(self.repo.attempts, {})

    def test_document_extraction_does_not_save_or_send(self):
        result = self.client.post("/v1/cv/extract", headers=HEADERS, files={"file":("cv.txt", b"Python developer", "text/plain")})
        self.assertEqual(result.json(), {"text":"Python developer","truncated":False})
        self.assertEqual(self.repo.facts, {})
        self.provider.responses.parse.assert_not_called()
        self.assertEqual(self.client.post("/v1/cv/extract", headers=HEADERS,
            files={"file":("cv.exe", b"no", "application/octet-stream")}).status_code, 400)
        self.assertEqual(self.client.post("/v1/cv/extract", headers=HEADERS,
            files={"file":("cv.txt", b"a"*(2*1024*1024+1), "text/plain")}).status_code, 400)

    def test_docx_extraction(self):
        from docx import Document
        document = Document()
        document.add_paragraph("Python developer")
        stream = io.BytesIO()
        document.save(stream)
        result = self.client.post("/v1/cv/extract", headers=HEADERS, files={"file":("cv.docx", stream.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
        self.assertEqual(result.json()["text"], "Python developer")


if __name__ == "__main__":
    unittest.main()
