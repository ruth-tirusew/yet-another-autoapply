"""The Gemini API key travels in a header, never in the URL."""

from __future__ import annotations

import json
import unittest
from unittest import mock

import requests

from src.llm.providers.gemini import GeminiProvider

OK = {"candidates": [{"content": {"parts": [{"text": "hi"}]}}]}


class GeminiKeyHeaderTests(unittest.TestCase):
    def test_chat_sends_key_in_header_not_url(self):
        resp = requests.Response()
        resp.status_code = 200
        resp._content = json.dumps(OK).encode()
        with mock.patch("src.llm.providers.retry.requests.post", return_value=resp) as post:
            out = GeminiProvider("secret-key").chat("m", [{"role": "user", "content": "x"}])
        self.assertEqual(out, "hi")
        url = post.call_args.args[0]
        self.assertNotIn("secret-key", url)
        self.assertEqual(post.call_args.kwargs["headers"], {"x-goog-api-key": "secret-key"})


if __name__ == "__main__":
    unittest.main()
