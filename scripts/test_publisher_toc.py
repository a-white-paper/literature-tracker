"""Offline regression tests for strict publisher graphical-abstract extraction."""

import unittest
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError
import json

from publisher_toc import canonical_doi, parse_feed, GraphicHTMLParser, ACSListingParser
from fetch_toc import extract_toc_for_paper, backfill_batch
from archive_toc import graphical_refs, search_archive_batch, prepare_archive_rows
from publisher_toc import image_access_status, ISSUE_FEEDS


class PublisherTOCTests(unittest.TestCase):
    """Check exact matching, explicit evidence, and safe fallbacks."""

    def test_rss_description(self):
        """Check RSS description."""
        raw = b"""<rss><channel>
        <item><guid>https://doi.org/10.1039/D6SC00001A</guid>
        <description><![CDATA[<img src="http://pubs.rsc.org/image/d6sc00001a-ga.jpg">]]></description>
        </item><item><guid>https://doi.org/10.1039/d6sc00002a</guid>
        <description><![CDATA[<img src="https://pubs.rsc.org/image/figure1.jpg">]]></description>
        </item></channel></rss>"""
        self.assertEqual(parse_feed(raw, "https://feeds.rsc.org/rss/SC", "rsc"),
                         {"10.1039/d6sc00001a": "https://pubs.rsc.org/image/d6sc00001a-ga.jpg"})

    def test_atom_explicit_label_and_lazy_image(self):
        """Check atom explicit label and lazy image."""
        raw = b"""<feed xmlns="http://www.w3.org/2005/Atom">
        <entry><id>https://doi.org/10.1002/anie.202600001</id>
        <summary type="html">&lt;figure class="graphical-abstract"&gt;
        &lt;img data-src="/images/article.jpg" src="/placeholder.png"&gt;&lt;/figure&gt;</summary></entry>
        </feed>"""
        self.assertEqual(parse_feed(raw, "https://onlinelibrary.wiley.com/feed/x", "wiley"),
                         {"10.1002/anie.202600001": "https://onlinelibrary.wiley.com/images/article.jpg"})

    def test_ambiguous_and_unrelated_images_rejected(self):
        """Check ambiguous and unrelated images rejected."""
        raw = b"""<rss><channel>
        <item><guid>10.1021/acs.test.1</guid>
        <description><![CDATA[<img alt="Graphical abstract" src="https://pubs.acs.org/a.jpg">
        <img alt="Graphical abstract" src="https://pubs.acs.org/b.jpg">]]></description></item>
        <item><guid>10.1021/acs.test.2</guid>
        <description><![CDATA[<img src="https://example.org/figure-toc.jpg">]]></description></item>
        <item><guid>10.1021/acs.test.3</guid>
        <description><![CDATA[<img alt="Graphical abstract" src="https://pubs.acs.org/logo.png">]]></description></item>
        <item><guid>10.1002/anie.123</guid>
        <description><![CDATA[<img alt="Graphical abstract" src="https://pubs.acs.org/test.jpg">]]></description></item>
        </channel></rss>"""
        self.assertEqual(parse_feed(raw, "https://pubs.acs.org/rss/x", "acs"), {})

    def test_page_metadata(self):
        """Check page metadata."""
        parser = GraphicHTMLParser("https://pubs.acs.org/article", "acs")
        parser.feed('<meta property="og:image" content="/cover.jpg">'
                    '<meta name="citation_graphical_abstract" content="/graphic.png">'
                    '<img alt="Figure 1" src="/ordinary.png">')
        self.assertEqual(parser.images, ["https://pubs.acs.org/graphic.png"])

    def test_doi_matching_and_archive(self):
        """Check DOI matching and archive."""
        paper = {"doi": "10.1039/D6SC00001A", "title": "Example"}
        feed = {"10.1039/d6sc00001a": ("https://pubs.rsc.org/new.png", "feed")}
        cache = {"doi:10.1039/d6sc00001a": ("https://pubs.rsc.org/old.png", "graphical abstract", "archive")}
        with patch("fetch_toc.article_pages") as pages, patch("fetch_toc.image_access_status", return_value="verified"):
            self.assertEqual(extract_toc_for_paper(paper, cache, feed),
                             cache["doi:10.1039/d6sc00001a"])
            self.assertEqual(extract_toc_for_paper(paper, {}, feed),
                             ("https://pubs.rsc.org/new.png", "graphical abstract", "feed"))
            self.assertEqual(extract_toc_for_paper(paper, cache, {}),
                             ("https://pubs.rsc.org/old.png", "graphical abstract", "archive"))
            pages.assert_not_called()

    def test_failed_feed_image_preserves_archive(self):
        """Check failed feed image preserves archive."""
        paper = {"doi": "10.1039/d6sc00001a"}
        feed = {"10.1039/d6sc00001a": ("https://pubs.rsc.org/new.png", "feed")}
        cache = {"doi:10.1039/d6sc00001a": ("https://pubs.rsc.org/old.png", "graphical abstract", "archive")}
        with patch("fetch_toc.image_access_status", return_value="http_403"), patch("fetch_toc.article_pages", return_value=[]):
            self.assertEqual(extract_toc_for_paper(paper, cache, feed), cache["doi:10.1039/d6sc00001a"])

    def test_open_archive_only_explicit_graphical_abstract(self):
        """Check open archive only explicit graphical abstract."""
        raw = b"""<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta>
        <article-id pub-id-type="doi">10.1021/test.1</article-id>
        <abstract abstract-type="graphical"><graphic xlink:href="ga.png"/></abstract>
        </article-meta></front><body><fig><label>Figure 1</label>
        <graphic xlink:href="ordinary.png"/></fig></body></article>"""
        self.assertEqual(graphical_refs(raw, "10.1021/test.1"), ["ga.png"])
        self.assertEqual(graphical_refs(raw, "10.1021/test.2"), [])

    def test_archive_backfill_and_status(self):
        """Check archive backfill and status."""
        info = {}
        with patch("fetch_toc.archive_graphics", return_value=[("https://europepmc.org/image.png", "xml")]), patch("fetch_toc.image_access_status", return_value="verified"):
            self.assertEqual(extract_toc_for_paper({"doi": "10.1021/test.1"}, {}, {}, info, True),
                             ("https://europepmc.org/image.png", "graphical abstract", "xml"))
        self.assertEqual(info["toc_status"], "verified")
        with patch("fetch_toc.article_pages", return_value=["https://pubs.acs.org/example"]), patch("fetch_toc.page_image_candidates", side_effect=HTTPError("https://pubs.acs.org/example", 403, "Forbidden", {}, None)):
            info = {}
            self.assertEqual(extract_toc_for_paper({"doi": "10.1021/test.1"}, {}, {}, info), ("", "", ""))
            self.assertEqual(info["toc_status"], "access_denied")

    def test_backfill_rotation(self):
        """Check backfill rotation."""
        papers = [{"date": "2026-10-01", "toc_archive_checked": "2026-12-12"},
                  {"date": "2026-11-01"}, {"date": "2026-10-01", "toc_url": "present"}]
        self.assertEqual(backfill_batch(papers, 1), {1})

    def test_current_issue_feed_path(self):
        """Check current issue feed path."""
        self.assertTrue(all(url.endswith("/currentIssue.xml") for _, url in ISSUE_FEEDS.values()))

    def test_archive_batch_exact_doi(self):
        """Check archive batch exact DOI."""
        raw = json.dumps({"resultList": {"result": [
            {"doi": "10.1021/test.1", "pmcid": "PMC1"},
            {"doi": "10.1021/test.3", "pmcid": "PMC3"}]}}).encode()
        with patch("archive_toc.get_bytes", return_value=raw) as request:
            rows = search_archive_batch(["10.1021/test.1", "10.1021/test.2"])
        self.assertEqual(len(rows["10.1021/test.1"]), 1)
        self.assertEqual(rows["10.1021/test.2"], [])
        self.assertNotIn("10.1021/test.3", rows)
        request.assert_called_once()
        with patch("archive_toc.current_versions", side_effect=TimeoutError), patch("archive_toc.search_archive_batch", side_effect=TimeoutError):
            rows, errors = prepare_archive_rows(["10.1021/test.1"])
        self.assertEqual(rows, {})
        self.assertEqual(errors, {"10.1021/test.1": "TimeoutError"})

    def test_image_response_diagnostics(self):
        """Check image response diagnostics."""
        with patch("publisher_toc.urlopen", side_effect=HTTPError("https://example.org/a.png", 403, "Forbidden", {}, None)) as request:
            self.assertEqual(image_access_status("https://example.org/a.png"), "http_403")
            request.assert_called_once()
        response = MagicMock()
        response.__enter__.return_value = response
        response.geturl.return_value = "https://example.org/a.png"
        response.headers = {"Content-Type": "text/html"}
        response.read.return_value = b"<html>error</html>"
        with patch("publisher_toc.urlopen", return_value=response):
            self.assertEqual(image_access_status("https://example.org/a.png"), "invalid_image_response")
        response.headers = {"Content-Type": "image/png"}
        from base64 import b64decode
        response.read.return_value = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")
        with patch("publisher_toc.urlopen", return_value=response):
            self.assertEqual(image_access_status("https://example.org/a.png"), "verified")

    def test_doi_version_preserved(self):
        """Check DOI version preserved."""
        self.assertEqual(canonical_doi("https://doi.org/10.26434/chemrxiv.123/v1"),
                         "10.26434/chemrxiv.123/v1")

    def test_acs_native_listing_matches_within_card(self):
        """Check ACS native listing matches within card."""
        parser = ACSListingParser("https://pubs.acs.org/jacsat/latest-articles")
        parser.feed("""
        <img src="/cover.jpg">
        <div class="al-article-box">
          <a href="https://doi.org/10.1021/jacs.6c00001">Paper one</a>
          <div class="featured-img-wrapper"><img data-src="/article1.jpg"></div>
        </div>
        <div class="al-article-box">
          <a href="https://doi.org/10.1021/jacs.6c00002">Paper two</a>
          <a href="https://doi.org/10.1021/jacs.6c00003">Related paper</a>
          <div class="featured-img-wrapper"><img src="/ambiguous.jpg"></div>
        </div>
        <div class="al-article-box">
          <a href="https://doi.org/10.1021/jacs.6c00004">Paper four</a>
          <img src="/ordinary.jpg">
        </div>
        """)
        self.assertEqual(parser.index,
                         {"10.1021/jacs.6c00001": "https://pubs.acs.org/article1.jpg"})

    def test_actual_publisher_feed_patterns(self):
        """Check actual publisher feed patterns."""
        acs = b"""<rss><channel><item><guid>10.1021/acs.orglett.6c04578</guid>
        <description><![CDATA[<img src="https://acs.silverchair-cdn.com/acs/content_public/journal/orlef7/pap/10.1021_acs.orglett.6c04578/1/ol6c04578_0005.svg?Expires=2147483647&amp;Signature=example">]]></description></item>
        <item><guid>10.1021/acs.orglett.6c04579</guid>
        <description><![CDATA[<img src="https://acs.silverchair-cdn.com/acs/content_public/journal/orlef7/pap/10.1021_acs.orglett.6c04578/1/ol6c04578_0005.svg">]]></description></item></channel></rss>"""
        images = parse_feed(acs, "https://pubs.acs.org/rss/orlef7/asap.xml", "acs")
        self.assertEqual(list(images), ["10.1021/acs.orglett.6c04578"])
        self.assertIn("&Signature=example", images["10.1021/acs.orglett.6c04578"])
        rsc = b"""<rss><channel><item><guid>10.1039/d6sc07851f</guid>
        <description><![CDATA[<img src="https://rscj.silverchair-cdn.com/rscj/content_public/journal/sc/pap/10.1039_d6sc07851f/1/m_d6sc07851f-ga.png">]]></description></item></channel></rss>"""
        self.assertEqual(len(parse_feed(rsc, "http://feeds.rsc.org/rss/SC", "rsc")), 1)
        wiley = b"""<rss><channel><item><guid>10.1002/anie.202623913</guid>
        <description><![CDATA[<img src="https://onlinelibrary.wiley.com/cms/asset/example/anie76019-gra-0001-m.png">]]></description></item></channel></rss>"""
        self.assertEqual(len(parse_feed(wiley, "https://onlinelibrary.wiley.com/feed/15213773/most-recent", "wiley")), 1)

    def test_invalid_feed(self):
        """Check invalid feed."""
        for raw in (b"<html/>", b"<!DOCTYPE rss><rss/>"):
            with self.assertRaises(ValueError):
                parse_feed(raw, "https://feeds.rsc.org/rss/SC", "rsc")


if __name__ == "__main__":
    unittest.main()
