"""JSON API items without a url must never get an invented link."""

import unittest
from unittest.mock import patch

from src.crawler.adapters.json_api import JsonApiAdapter


def _adapter(label: str) -> JsonApiAdapter:
    return JsonApiAdapter({"id": label.lower(), "name": label, "adapter": "json_api", "source_label": label})


ITEM = {"id": "01a13dc6-bda6-776d-9cda-1083997ed210", "title": "Senior Software Engineer", "location": "Worldwide"}


class MissingUrlTests(unittest.TestCase):
    def test_item_without_url_is_dropped_not_given_a_remoteok_link(self):
        with patch("src.crawler.adapters.json_api.is_relevant", return_value=True):
            job = _adapter("4DayWeek")._map_item(dict(ITEM), "4DayWeek", False)
        self.assertIsNone(job)

    def test_item_with_its_own_url_is_kept(self):
        item = {**ITEM, "url": "https://example.com/jobs/1"}
        with patch("src.crawler.adapters.json_api.is_relevant", return_value=True):
            job = _adapter("RemoteOK")._map_item(item, "RemoteOK", False)
        self.assertEqual(job["url"], "https://example.com/jobs/1")

    def test_slug_fallback_only_applies_to_himalayas(self):
        item = {**ITEM, "slug": "senior-engineer"}
        with patch("src.crawler.adapters.json_api.is_relevant", return_value=True):
            himalayas = _adapter("Himalayas")._map_item(dict(item), "Himalayas", False)
            other = _adapter("Other")._map_item(dict(item), "Other", False)
        self.assertEqual(himalayas["url"], "https://himalayas.app/jobs/senior-engineer")
        self.assertIsNone(other)


if __name__ == "__main__":
    unittest.main()
