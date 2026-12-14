"""Offline coverage for source selection, verification and failure attribution."""
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from fetch_toc import archive_lookup, enrich_one
from feed_history import journal_feed
from archive_toc import graphical_refs
from publisher_toc import (image_access_status, FEEDS, FEED_ALTERNATIVES, NON_ARTICLE, fetch_feed, matches_image_doi,
                           mdpi_assets, mdpi_graphic, retain_recent_feed_links, verified_feed_links)

DOI = "10.3390/molecules31224079"
KEY, SOURCE, IMAGE = mdpi_assets(DOI)
XML = f"""<article article-type="research-article"><front><article-meta>
<article-id pub-id-type="doi">{DOI}</article-id>
<article-id pub-id-type="publisher-id">{KEY}</article-id>
</article-meta></front></article>"""


def response(url, raw):
    """Simulate a bounded HTTP response at a known final URL."""
    result = MagicMock()
    result.__enter__.return_value = result
    result.geturl.return_value = url
    result.read.return_value = raw.encode()
    return result


class SourceTests(unittest.TestCase):
    """Keep publisher evidence specific to one article."""

    def test_ineligible_media(self):
        """A manuscript without open media must not be reported as lacking a label."""
        raw = ('{"pmcid":"PMC42","version":1,"doi":"' + DOI + '",'
               '"is_pmc_openaccess":false,"is_retracted":false}').encode()
        info = {}
        with patch("archive_toc.get_bytes", return_value=raw) as read:
            self.assertFalse(archive_lookup(DOI, [{"doi": DOI, "version": "PMC42.1"}], None, info))
            self.assertEqual(info["toc_archive_result"], "ineligible_media")
            self.assertEqual(read.call_count, 1)

    def test_repeated_jats_role(self):
        """Repeated role labels must not hide an unambiguous graphical abstract."""
        raw = XML.replace("</article-meta>", '<abstract abstract-type="graphical"><title>Graphical Abstract</title>'
                          '<p><graphic href="ga.webp"/></p></abstract></article-meta>')
        self.assertEqual(graphical_refs(raw.encode(), DOI), ["ga.webp"])
        self.assertFalse(graphical_refs(raw.encode(), DOI + "x"))
        other = raw.replace("graphical", "summary").replace("Graphical Abstract", "Abstract")
        self.assertFalse(graphical_refs(other.encode(), DOI))

    def test_atomic_retry(self):
        """A transient Windows lock must not replace or truncate the original file."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cache.json"
            path.write_text("{}", encoding="utf-8")
            with patch.object(Path, "replace", side_effect=PermissionError), patch("publisher_toc.time.sleep") as sleep:
                with self.assertRaises(PermissionError):
                    retain_recent_feed_links({DOI: (IMAGE, SOURCE)}, path)
                self.assertEqual(sleep.call_count, 3)
                self.assertEqual(path.read_text(encoding="utf-8"), "{}")

    def test_exact_jats(self):
        """Require a single DOI and publisher ID and a dedicated image path."""
        self.assertEqual(KEY, "molecules-31-04079")
        self.assertEqual(mdpi_assets("10.3390/catal16121106")[0], "catalysts-16-01106")
        self.assertTrue(matches_image_doi(IMAGE, DOI))
        self.assertFalse(matches_image_doi(IMAGE, DOI + "0"))
        self.assertFalse(matches_image_doi(IMAGE.replace("-ag.", "-g001."), DOI))
        with patch("publisher_toc.urlopen") as get:
            self.assertIsNone(mdpi_graphic(DOI + "/v2"))
            get.assert_not_called()
            for raw in (XML.replace(DOI, DOI + "0"), XML.replace(KEY, KEY + "0"),
                        XML.replace("research-article", "correction"),
                        XML.replace("</article-meta>", '<article-id pub-id-type="doi">other</article-id></article-meta>'),
                        '<!ENTITY test "x">' + XML):
                get.return_value = response(SOURCE, raw)
                self.assertIsNone(mdpi_graphic(DOI))
            get.return_value = response(SOURCE + "?redirect", XML)
            self.assertIsNone(mdpi_graphic(DOI))
            get.return_value = response(SOURCE, XML)
            self.assertEqual(mdpi_graphic(DOI), (IMAGE, SOURCE))

    def test_mdpi_payload(self):
        """Reject redirects and mismatched MIME types even on a known asset slot."""
        with patch("publisher_toc.urlopen") as get:
            for url, mime, reason in [(IMAGE, "image/jpeg", "invalid_image_response"),
                                      (IMAGE + "?other", "image/png", "redirect_error")]:
                get.return_value = response(url, "not an image")
                get.return_value.headers = {"Content-Type": mime}
                self.assertEqual(image_access_status(IMAGE), reason)

    def test_mdpi_verification(self):
        """A vacant slot is inconclusive and the bytes must be checked before publication."""
        with patch("publisher_toc.urlopen", return_value=response(SOURCE, XML)), \
                patch("fetch_toc.article_pages", return_value=[]) as pages, \
                patch("fetch_toc.image_access_status", return_value="verified") as check:
            _, updated = enrich_one(0, {"doi": DOI}, {}, {})
            check.assert_called_once_with(IMAGE)
            self.assertEqual((updated["toc_url"], updated["toc_source"]), (IMAGE, SOURCE))
            pages.assert_not_called()
            check.return_value = "http_404"
            _, absent = enrich_one(0, {"doi": DOI}, {}, {}, retry_page=True)
            self.assertEqual(absent["toc_status"], "not_found")
            self.assertFalse(absent["toc_url"])
            check.return_value = "invalid_image_response"
            _, broken = enrich_one(0, {"doi": DOI}, {}, {}, retry_page=True)
            self.assertEqual(broken["toc_failure_stage"], "image")
            self.assertFalse(broken["toc_url"])

    def test_diagnostics(self):
        """Attribute failures to the failing step and clear stale fields on recovery."""
        paper = {"doi": DOI}
        with patch("fetch_toc.mdpi_graphic", return_value=None), \
                patch("fetch_toc.article_pages", return_value=[SOURCE]), \
                patch("fetch_toc.page_image_candidates", side_effect=HTTPError(SOURCE, 403, "", {}, None)):
            _, failed = enrich_one(0, paper, {}, {}, retry_page=True)
            self.assertEqual(failed["toc_failure_stage"], "article_page")
            _, archive = enrich_one(0, paper, {}, {}, True, [], "http_410")
            self.assertEqual(archive["toc_failure_stage"], "archive")
            self.assertEqual(archive["toc_status"], "request_failed")
        with patch("fetch_toc.image_access_status", return_value="verified"):
            _, ok = enrich_one(0, failed, {}, {DOI: (IMAGE, SOURCE)})
            self.assertNotIn("toc_failure_stage", ok)
            self.assertNotIn("toc_reason", ok)

    def test_backup_outlives_feed(self):
        """Promote a reverified backup after permanent loss, preserving the previous URL."""
        primary = "https://example.org/old.png"
        paper = dict(doi=DOI, toc_url=primary, toc_kind="graphical abstract", toc_checked="2023-01-01",
                     toc_source="old", toc_backup_url=IMAGE, toc_backup_checked="2023-01-02", toc_backup_source=SOURCE)
        with patch("fetch_toc.image_access_status", side_effect=["http_410", "verified"]):
            _, result = enrich_one(0, paper, {}, {})
            self.assertEqual((result["toc_url"], result["toc_backup_url"]), (IMAGE, primary))
        for failure in ("http_403", "TimeoutError"):
            with patch("fetch_toc.image_access_status", return_value=failure) as check:
                _, held = enrich_one(0, paper, {}, {})
                check.assert_called_once_with(primary)
                self.assertEqual(held["toc_url"], primary)

    def test_complementary_feeds(self):
        """Keep primary provenance and add unique records even after a non-empty feed."""
        self.assertEqual(journal_feed("10.1002/aenm.12345"), FEED_ALTERNATIVES["Advanced Energy Materials"])
        self.assertEqual(journal_feed("10.1002/cmtd.12345"), FEED_ALTERNATIVES["Chemistry–Methods"])
        self.assertFalse(journal_feed("10.1002/anie.12345"))
        name = "ChemistrySelect"
        primary = FEEDS[name][1]
        extra = FEED_ALTERNATIVES[name]
        first = response(primary, "<rss/>")
        second = response(extra, "<rss/>")
        with patch("publisher_toc.urlopen", side_effect=[first, second]), \
                patch("publisher_toc.parse_feed", side_effect=[{"a": "first"}, {"a": "other", "b": "second"}]):
            self.assertEqual(fetch_feed((name, FEEDS[name])), {"a": ("first", primary), "b": ("second", extra)})
        with patch("publisher_toc.urlopen", side_effect=[first, TimeoutError]), \
                patch("publisher_toc.parse_feed", return_value={"a": "first"}):
            self.assertEqual(fetch_feed((name, FEEDS[name])), {"a": ("first", primary)})
        with patch("publisher_toc.urlopen", side_effect=HTTPError(primary, 429, "", {}, None)) as get:
            self.assertFalse(fetch_feed((name, FEEDS[name])))
            self.assertEqual(get.call_count, 1)

    def test_title_and_proof(self):
        """Avoid substring exclusions and preserve proof without extending its lifetime."""
        self.assertFalse(NON_ARTICLE.search("Discovery and recovery of catalysts"))
        self.assertTrue(NON_ARTICLE.search("Front Cover: Catalysis"))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cache.json"
            pair = {DOI: (IMAGE, SOURCE)}
            retain_recent_feed_links({}, path, date(2026, 1, 1), verified=pair)
            retain_recent_feed_links(pair, path, date(2026, 2, 10))
            self.assertIn("doi:" + DOI, verified_feed_links(path, date(2026, 2, 12)))
            self.assertFalse(verified_feed_links(path, date(2026, 3, 12)))
            retain_recent_feed_links({DOI: (IMAGE, "another")}, path, date(2026, 2, 15))
            self.assertFalse(verified_feed_links(path, date(2026, 2, 16)))
