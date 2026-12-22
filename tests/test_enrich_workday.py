"""Workday postings must be fetched from the CXS API; JSON redirect stubs are never a description."""

import unittest
from unittest.mock import MagicMock, patch

from src import enrich


class StubDescriptionTests(unittest.TestCase):
    def test_workday_redirect_json_is_a_stub(self):
        self.assertTrue(enrich.is_stub_description('{"widget":"redirect","url":"/external/job/x","externalSpa":true}'))

    def test_short_text_is_a_stub(self):
        self.assertTrue(enrich.is_stub_description("Apply now"))
        self.assertTrue(enrich.is_stub_description(None))

    def test_real_posting_is_not_a_stub(self):
        self.assertFalse(enrich.is_stub_description("Responsibilities include building services. " * 10))


class WorkdayDescriptionTests(unittest.TestCase):
    URL = "https://caci.wd1.myworkdayjobs.com/en-US/external/job/Remote-Any-State/Cloud-Software-Engineer_331098"

    def test_uses_cxs_endpoint_and_includes_country(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {
            "jobPostingInfo": {
                "jobDescription": "<p>Build cloud services.</p>",
                "location": "Remote (Any State)",
                "country": {"descriptor": "United States of America"},
            }
        }
        with patch.object(enrich, "get", return_value=resp) as get:
            text = enrich._workday_description(self.URL)
        get.assert_called_once()
        self.assertEqual(
            get.call_args.args[0],
            "https://caci.wd1.myworkdayjobs.com/wday/cxs/caci/external/job/Remote-Any-State/Cloud-Software-Engineer_331098",
        )
        self.assertIn("Country: United States of America", text)
        self.assertIn("Build cloud services.", text)

    def test_non_workday_url_is_ignored(self):
        self.assertEqual(enrich._workday_description("https://example.com/jobs/1"), "")


class ClosedPostingTests(unittest.TestCase):
    def test_workday_404_means_closed(self):
        resp = MagicMock(status_code=404)
        with patch.object(enrich, "get", return_value=resp):
            self.assertEqual(
                enrich._workday_lookup("https://ge.wd5.myworkdayjobs.com/site/job/Remote/Eng_R1"), ("", True)
            )

    def test_greenhouse_404_means_closed(self):
        resp = MagicMock(status_code=404)
        with patch.object(enrich, "get", return_value=resp) as get:
            result = enrich._greenhouse_lookup("https://jobs.dropbox.com/listing/1?gh_jid=8261911", "Dropbox")
        self.assertEqual(result, ("", True))
        self.assertIn("/boards/dropbox/jobs/8261911", get.call_args.args[0])


class GreenhouseLookupTests(unittest.TestCase):
    def test_decodes_escaped_html_and_adds_location(self):
        resp = MagicMock(status_code=200)
        resp.json.return_value = {
            "content": "&lt;p&gt;Build &lt;b&gt;data&lt;/b&gt; platforms.&lt;/p&gt;",
            "location": {"name": "Remote - Worldwide"},
        }
        with patch.object(enrich, "get", return_value=resp):
            text, closed = enrich._greenhouse_lookup(
                "https://www.harness.io/company/jobs/apply?gh_jid=5249667007", "Harnessinc"
            )
        self.assertFalse(closed)
        self.assertIn("Location: Remote - Worldwide", text)
        self.assertIn("Build", text)
        self.assertNotIn("&lt;", text)

    def test_url_without_gh_jid_is_ignored(self):
        self.assertEqual(enrich._greenhouse_lookup("https://example.com/jobs/1", "Acme"), ("", False))


if __name__ == "__main__":
    unittest.main()
