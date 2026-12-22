"""Regression tests: matcher workers keep the tenant, providers fall back to env keys."""

from __future__ import annotations

import unittest
from unittest import mock

from src.llm.factory import get_provider
from src.matcher import match_all
from src.tenant import get_tenant_user_id, set_tenant_user_id


class MatchWorkerTenantTests(unittest.TestCase):
    def tearDown(self):
        set_tenant_user_id(None)

    def test_workers_see_the_callers_tenant(self):
        seen: list[int | None] = []
        jobs = [{"id": i, "title": f"job {i}", "description_full": "x" * 600} for i in range(4)]  # above the 500-char minimum
        cfg = {"pipeline": {"match_workers": 2}, "matching": {"vector_prefilter_enabled": False}}

        def fake_match_job(job_id, **_):
            seen.append(get_tenant_user_id())

        set_tenant_user_id(7)
        with (
            mock.patch("src.matcher.get_config", return_value=cfg),
            mock.patch("src.matcher.reject_stale_postings", return_value={"rejected": 0}),
            mock.patch("src.matcher.get_jobs_by_status", return_value=jobs),
            mock.patch("src.matcher.is_stub_description", return_value=False),
            mock.patch("src.matcher.match_job", side_effect=fake_match_job),
            mock.patch("src.matcher.get_job", return_value={"status": "scored"}),
        ):
            match_all(limit=10, user_id=7)

        self.assertEqual(seen, [7] * len(jobs))


class ProviderKeyFallbackTests(unittest.TestCase):
    def _get(self, provider: str, stored: str | None, env: dict[str, str]):
        cfg = {"llm_provider": provider}
        with (
            mock.patch("src.llm.factory.get_merged_config", return_value=cfg),
            mock.patch("src.llm.factory.get_llm_api_key", return_value=stored),
            mock.patch.dict("os.environ", env, clear=True),
        ):
            return get_provider(1)

    def test_groq_uses_env_key_when_nothing_stored(self):
        self.assertEqual(self._get("groq", None, {"GROQ_API_KEY": "env-key"}).api_key, "env-key")

    def test_stored_key_wins_over_env(self):
        self.assertEqual(self._get("groq", "stored", {"GROQ_API_KEY": "env-key"}).api_key, "stored")

    def test_gemini_uses_env_key_when_nothing_stored(self):
        self.assertEqual(self._get("gemini", None, {"GEMINI_API_KEY": "g-key"}).api_key, "g-key")

    def test_missing_key_everywhere_raises(self):
        with self.assertRaises(RuntimeError):
            self._get("groq", None, {})


if __name__ == "__main__":
    unittest.main()
