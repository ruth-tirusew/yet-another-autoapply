"""GroqProvider retries rate limits, 5xx and network drops, but not client errors."""

from __future__ import annotations

import json
import unittest
from unittest import mock

import requests

from src.llm.providers import retry
from src.llm.providers.groq import GroqProvider

OK = {"choices": [{"message": {"content": "hi"}}]}


def _resp(status: int, headers: dict | None = None, body: dict | None = None) -> requests.Response:
    r = requests.Response()
    r.status_code = status
    r.headers.update(headers or {})
    r._content = json.dumps(body or {}).encode()
    return r


class GroqRetryTests(unittest.TestCase):
    def _run(self, side_effect):
        with (
            mock.patch("src.llm.providers.retry.requests.post", side_effect=side_effect) as post,
            mock.patch("src.llm.providers.retry.time.sleep") as sleep,
        ):
            out = GroqProvider("k").chat("m", [{"role": "user", "content": "x"}])
        return out, post, sleep

    def test_retries_429_using_retry_after(self):
        out, post, sleep = self._run([_resp(429, {"retry-after": "4"}), _resp(200, body=OK)])
        self.assertEqual(out, "hi")
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once_with(5.0)

    def test_retries_5xx_and_connection_errors(self):
        out, post, _ = self._run([_resp(503), requests.ConnectionError("dns"), _resp(200, body=OK)])
        self.assertEqual(out, "hi")
        self.assertEqual(post.call_count, 3)

    def test_client_error_is_not_retried(self):
        with self.assertRaises(requests.HTTPError):
            self._run([_resp(400)])

    def test_quota_exhaustion_fails_fast(self):
        with self.assertRaises(requests.HTTPError):
            self._run([_resp(429, {"retry-after": "388"})])

    def test_gives_up_after_max_attempts(self):
        with self.assertRaises(requests.ConnectionError):
            self._run([requests.ConnectionError("down")] * retry.MAX_ATTEMPTS)


if __name__ == "__main__":
    unittest.main()
