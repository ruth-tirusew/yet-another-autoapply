"""Tests for src/crawler/posted_date.py (posting-date parsing and JSON-LD extraction)."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from src.crawler.posted_date import (
    extract_json_ld_date_posted,
    normalize_posted_date,
    parse_posted_date,
)

UTC_2026_09_22 = datetime(2026, 9, 22, 12, 0, tzinfo=timezone.utc)


class ParsePostedDateTests(unittest.TestCase):
    def test_iso_with_offset_converted_to_utc(self):
        self.assertEqual(parse_posted_date("2026-09-22T08:00:00-04:00"), UTC_2026_09_22)

    def test_iso_with_z_suffix(self):
        self.assertEqual(parse_posted_date("2026-09-22T12:00:00Z"), UTC_2026_09_22)

    def test_naive_iso_assumed_utc(self):
        self.assertEqual(parse_posted_date("2026-09-22T12:00:00"), UTC_2026_09_22)

    def test_date_only(self):
        self.assertEqual(parse_posted_date("2026-09-22"), datetime(2026, 9, 22, tzinfo=timezone.utc))

    def test_unix_seconds_as_string_and_int(self):
        ts = int(UTC_2026_09_22.timestamp())
        self.assertEqual(parse_posted_date(str(ts)), UTC_2026_09_22)
        self.assertEqual(parse_posted_date(ts), UTC_2026_09_22)

    def test_unix_milliseconds(self):
        self.assertEqual(parse_posted_date(int(UTC_2026_09_22.timestamp() * 1000)), UTC_2026_09_22)

    def test_rfc_2822_from_rss(self):
        self.assertEqual(parse_posted_date("Tue, 22 Sep 2026 12:00:00 +0000"), UTC_2026_09_22)

    def test_unparseable_and_empty(self):
        for value in (None, "", "yesterday", "not a date"):
            self.assertIsNone(parse_posted_date(value), value)

    def test_normalize_returns_iso_utc_or_empty(self):
        self.assertEqual(normalize_posted_date("2026-09-22T08:00:00-04:00"), "2026-09-22T12:00:00+00:00")
        self.assertEqual(normalize_posted_date("garbage"), "")


def _page(*blocks: object) -> str:
    scripts = "".join(
        f'<script type="application/ld+json">{json.dumps(b)}</script>' for b in blocks
    )
    return f"<html><head>{scripts}</head><body>job</body></html>"


class JsonLdDatePostedTests(unittest.TestCase):
    def test_job_posting_date(self):
        html = _page({"@type": "JobPosting", "datePosted": "2026-09-22T12:00:00Z"})
        self.assertEqual(extract_json_ld_date_posted(html), "2026-09-22T12:00:00+00:00")

    def test_job_posting_inside_graph_after_other_nodes(self):
        html = _page(
            {"@type": "Organization", "name": "Acme"},
            {"@graph": [{"@type": "WebPage"}, {"@type": ["JobPosting"], "datePosted": "2026-09-22"}]},
        )
        self.assertEqual(extract_json_ld_date_posted(html), "2026-09-22T00:00:00+00:00")

    def test_ignores_dates_on_other_types(self):
        html = _page({"@type": "Article", "datePublished": "2026-01-01", "datePosted": "2026-01-01"})
        self.assertEqual(extract_json_ld_date_posted(html), "")

    def test_malformed_json_ld_is_skipped(self):
        html = '<script type="application/ld+json">{not json</script>' + _page(
            {"@type": "JobPosting", "datePosted": "2026-09-22"}
        )
        self.assertEqual(extract_json_ld_date_posted(html), "2026-09-22T00:00:00+00:00")

    def test_no_json_ld(self):
        self.assertEqual(extract_json_ld_date_posted("<html><body>x</body></html>"), "")


if __name__ == "__main__":
    unittest.main()
