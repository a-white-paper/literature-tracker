"""Exercise long-term archive integrity, dated lookups and isolated browser validation."""
import base64
import json
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs

from feed_history import history_feed, stream_matches, stream_query
from check_archive import check_archive
from fetch_toc import enrich_one, refresh_index
from local_toc import fill_only, from_page, inspect_one
from publisher_toc import retain_recent_feed_links, verified_feed_links

DOI = "10.1002/anie.3050517"
TITLE = "Rotaxane vs. Non‐Threaded Complex"
FEED = "https://onlinelibrary.wiley.com/feed/15213773/most-recent"
IMAGE = ("https://onlinelibrary.wiley.com/cms/asset/"
         "a2989672-86a8-44d3-8fed-0a93eac116ff/anie75754-gra-0001-m.png")
ARTICLE = "https://onlinelibrary.wiley.com/doi/" + DOI


class HistoryAndIndexTests(unittest.TestCase):
    """Require explicit TOC evidence and keep archival lifetime distinct from proof lifetime."""

    def test_ange_article_and_asset_numbers(self):
        """Reject an image from a related paper when asset numbers differ from DOI suffixes."""
        self.assertEqual(history_feed(DOI), FEED)
        row = {"title": TITLE, "originId": DOI, "origin": {"streamId": "feed/" + FEED},
               "keywords": ["RESEARCH ARTICLE"], "alternate": [{"href": ARTICLE + "?af=R"}],
               "content": {"content": f'<img src="{IMAGE}" alt="{TITLE}"><p>Summary</p>'}}
        target = {DOI: {"title": TITLE}}
        self.assertEqual(stream_matches([row], FEED, target), {DOI: (IMAGE, FEED)})
        for bad in [dict(row, title="Other"), dict(row, originId=DOI + "1"),
                    dict(row, keywords=["Cover"]), dict(row, alternate=[{"href": ARTICLE + "3"}]),
                    dict(row, content={"content": f'<img src="{IMAGE}" alt="Other">'}),
                    dict(row, content={"content": row["content"]["content"].replace("-gra-", "-fig-")})]:
            self.assertFalse(stream_matches([bad], FEED, target))
        self.assertFalse(stream_matches([row], FEED, {DOI: {"title": "Other"}}))

    def test_sample_window(self):
        """Keep requests in the documented 31-day window without exposing private paper data."""
        wanted = {DOI: {"date": "2026-11-14"}, "other": {"date": "2026-12-05"}}
        params = []
        for hour in [0, 12]:
            now = datetime(2026, 12, 14, hour, tzinfo=timezone.utc)
            query = stream_query(FEED, wanted, now)
            self.assertNotIn("3050517", query)
            args = parse_qs(query)
            self.assertEqual(args["count"], ["50"])
            self.assertGreater(int(args["newerThan"][0]), (now.timestamp() - 31 * 86400) * 1000)
            params.append(args["newerThan"])
        self.assertNotEqual(*params)
        self.assertNotIn("newerThan", stream_query(FEED, {DOI: {"date": "2025-03-01"}}, now))

    def test_late_arrival(self):
        """Recover a DOI after a year without presenting stale proof as verification."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "index.json"
            earlier, today = date(2025, 1, 2), date(2026, 1, 2)
            retain_recent_feed_links({}, path, earlier, verified={DOI: (IMAGE, FEED)})
            self.assertFalse(verified_feed_links(path, today))
            self.assertFalse(retain_recent_feed_links({}, path, today))
            self.assertEqual(retain_recent_feed_links({}, path, today, wanted={DOI})[DOI], (IMAGE, FEED))
            self.assertEqual(json.loads(path.read_bytes())[DOI]["seen"], earlier.isoformat())
            fresh = IMAGE + "?fresh"
            retain_recent_feed_links({DOI: (fresh, FEED)}, path, today)
            result = retain_recent_feed_links({}, path, today, history={DOI: (IMAGE, FEED)})
            self.assertEqual(result[DOI][0], fresh)
            self.assertFalse(verified_feed_links(path, today))

    def test_history_and_bad_cache(self):
        """Persist secondary candidates without verification and fail closed on corruption."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "index.json"
            retain_recent_feed_links({}, path, history={DOI: (IMAGE, FEED)})
            self.assertEqual(json.loads(path.read_bytes())[DOI]["origin"], "history")
            self.assertFalse(verified_feed_links(path))
            path.write_text('{"bad": null}', encoding="utf-8")
            with self.assertRaises(ValueError):
                retain_recent_feed_links({}, path)
            self.assertEqual(path.read_text(), '{"bad": null}')

    def test_backup_ownership(self):
        """Reject duplicate, shared or unsourced backups even if both URLs are valid."""
        primary = IMAGE.replace("75754", "76543")
        paper = dict(doi=DOI, title=TITLE, toc_url=primary, toc_kind="graphical abstract",
                     toc_backup_url=IMAGE, toc_backup_source=FEED, toc_backup_checked="2026-12-14")
        check_archive([], [paper], {})
        for bad in [dict(paper, toc_backup_url=primary), dict(paper, toc_backup_source=""),
                    dict(paper, toc_backup_checked=""), dict(paper, toc_url="")]:
            with self.assertRaises(ValueError):
                check_archive([], [bad], {})
        other = dict(paper, doi="10.1002/anie.1111111", toc_url=IMAGE, toc_backup_url="")
        with self.assertRaises(ValueError):
            check_archive([], [paper, other], {})

    def test_promote_backup(self):
        """Keep the original as a backup if a previously verified alternative takes over."""
        primary = IMAGE.replace("75754", "76543")
        paper = dict(doi=DOI, title=TITLE, toc_url=primary, toc_kind="graphical abstract",
                     toc_source=ARTICLE, toc_checked="2024-01-01", toc_status="verified",
                     toc_backup_url=IMAGE, toc_backup_source=FEED, toc_backup_checked="2024-01-01")
        with patch("fetch_toc.image_access_status", side_effect=["http_404", "verified"]):
            _, updated = enrich_one(0, paper, {}, {DOI: (IMAGE, FEED)})
        self.assertEqual((updated["toc_url"], updated["toc_backup_url"]), (IMAGE, primary))
        self.assertEqual(updated["toc_backup_source"], ARTICLE)
        check_archive([paper], [updated], {})

    def test_lightweight_index(self):
        """An index-only update must not run article enrichment or mirror queries."""
        with TemporaryDirectory() as folder, patch("fetch_toc.history_index") as history, \
                patch("fetch_toc.load_feed_index", return_value={DOI: (IMAGE, FEED)}):
            self.assertIn(DOI, refresh_index([], Path(folder) / "cache.json"))
            history.assert_not_called()


class LocalBrowserTests(unittest.TestCase):
    """Never treat a browser preview, refusal, or unverified file as a new TOC."""

    def test_article_page(self):
        """Require a matching article identity and one explicit image in a publisher page."""
        html = f'<meta name="citation_doi" content="{DOI}"><img src="{IMAGE}" alt="Graphical Abstract">'
        self.assertEqual(from_page(html, ARTICLE, DOI), IMAGE)
        self.assertFalse(from_page(html.replace(DOI, DOI + "2"), ARTICLE, DOI))
        self.assertFalse(from_page(html.replace("Graphical Abstract", "Figure 1").replace("-gra-", "-fig-"),
                                   ARTICLE, DOI))
        self.assertFalse(from_page(html.replace("onlinelibrary.wiley.com", "example.org"), ARTICLE, DOI))

    def test_blocked_and_invalid(self):
        """Skip blocked hosts for the rest of the scan and reject fake PNG responses."""
        blocked = set()
        paper = {"doi": DOI}
        index = {DOI: {"image": IMAGE, "source": FEED, "evidence_version": 2}}
        denied = lambda *_: {"status": "blocked"}
        self.assertEqual(inspect_one(paper, index, denied, blocked)["status"], "blocked")
        self.assertEqual(inspect_one(paper, index, None, blocked)["status"], "skipped_blocked_host")
        fake = lambda *_: {"status": "decoded", "mime": "image/png", "data": base64.b64encode(b"html")}
        self.assertEqual(inspect_one(paper, index, fake, set())["status"], "invalid_image")

    def test_fill_only(self):
        """Do not replace prior images, change metadata or reuse duplicate content."""
        paper = {"doi": DOI, "title": TITLE, "toc_status": "access_denied", "toc_reason": "http_403"}
        row = {"doi": DOI, "status": "verified", "image": IMAGE, "source": FEED, "sha256": "sample"}
        updated = fill_only([paper], [row], "today")[0]
        self.assertEqual(updated["title"], TITLE)
        self.assertNotIn("toc_reason", updated)
        self.assertEqual(fill_only([updated], [dict(row, image="changed")], "later"), [updated])
        other = dict(paper, doi="10.1002/anie.1111111")
        result = fill_only([paper, other], [row, dict(row, doi=other["doi"], image=IMAGE+"?v=1")], "today")
        self.assertEqual(result[1], other)
