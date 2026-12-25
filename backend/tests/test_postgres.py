"""Integration suite. Run ONLY against a throwaway database."""
from datetime import date
import os
import unittest

from hirebee_api.config import Settings
from hirebee_api.db import PostgresRepository, QuotaExceeded, token_digest
from hirebee_api.feed import FeedError
from test_backend import NOW, listing


@unittest.skipUnless(os.getenv("HIREBEE_TEST_POSTGRES") == "1", "requires disposable PostgreSQL")
class PostgresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.repo = PostgresRepository(Settings(account_ai_daily_limit=2, global_ai_daily_limit=3))
        cls.repo.migrate()
        cls.repo.migrate()

    def test_accounts_feed_and_quota(self):
        repo = self.repo
        account, token = repo.create_account()
        other, other_token = repo.create_account()
        self.addCleanup(repo.delete_account, account)
        self.addCleanup(repo.delete_account, other)
        self.assertTrue(repo.ready())
        self.assertEqual(repo.account_for_token(token_digest(token)), account)
        self.assertIsNone(repo.account_for_token(token))
        repo.put_profile(account, [{"id":"F01","text":"Built Python scripts"}])
        self.assertEqual(repo.get_profile(other), [])
        self.assertEqual(repo.get_profile(account)[0]["id"], "F01")
        repo.replace_feed(NOW, [listing()])
        self.assertEqual(repo.list_jobs(q="python", now=NOW)["total"], 1)
        self.assertEqual(repo.list_jobs(q="' OR 1=1 --", now=NOW)["total"], 0)
        self.assertIsNotNone(repo.get_job("test-job", now=NOW))
        with self.assertRaises(FeedError):
            repo.replace_feed(NOW-1, [])
        self.assertIsNotNone(repo.get_job("test-job", now=NOW))
        self.assertIsNone(repo.get_job("test-job", now=NOW+3601))
        day = date(2099, 1, 1)
        with repo.connect() as conn:
            conn.execute("DELETE FROM ai_global_usage WHERE day=%s", (day,))
        self.assertEqual(repo.reserve_ai_attempt(account, day), 1)
        self.assertEqual(repo.reserve_ai_attempt(account, day), 0)
        with self.assertRaises(QuotaExceeded):
            repo.reserve_ai_attempt(account, day)
        self.assertEqual(repo.reserve_ai_attempt(other, day), 1)
        with self.assertRaises(QuotaExceeded):
            repo.reserve_ai_attempt(other, day)
        repo.delete_account(account)
        self.assertIsNone(repo.account_for_token(token_digest(token)))
        self.assertEqual(repo.get_profile(account), [])


if __name__ == "__main__":
    unittest.main()
