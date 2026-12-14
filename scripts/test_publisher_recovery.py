"""Regression tests for exact linking, OA evidence, HTTP status and retention."""

import hashlib
import json
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

from archive_toc import archive_graphics, get_bytes, graphical_refs
from check_archive import check_archive
from fetch_toc import (backfill_batch, crossref_article_pages, enrich_one, page_image_candidates,
                       page_retry_batch)
from pmc_open import current_versions, open_graphics
from publisher_toc import (elsevier_graphic, http_status, image_matches_type, matches_image_doi,
                           parse_feed, retain_recent_feed_links,
                           springer_abstract_images, verified_feed_links)

DOI = "10.1002/ejoc.70884"
FEED = "https://onlinelibrary.wiley.com/feed/10990690/most-recent"
IMAGE = ("https://chemistry-europe.onlinelibrary.wiley.com/cms/asset/"
         "097009c2-cac2-4951-bf19-09d5a58bd5f2/ejoc70884-blkfxd-0001-m.png")
# Structural excerpt of the 2026-12-13 publisher feed. Prose omitted.
ITEM = f"""<item><guid>{DOI}</guid><category>Research Article</category>
<source>Wiley: European Journal of Organic Chemistry: Table of Contents</source>
<content:encoded><![CDATA[<img src="{IMAGE}" alt="Title"/>
<p>Summary</p><br/><p>Full abstract</p>]]></content:encoded></item>"""


def parse_items(items):
    """Return the graphic index for a string of Wiley item elements."""
    return parse_feed(('<rss xmlns:content="urn:content">' + items + '</rss>').encode(), FEED, "wiley")


class RecoveryTests(unittest.TestCase):
    """Exercise evidence boundaries and scheduled-update failure handling."""

    def test_dedicated_acs_toc(self):
        """Prefer the exact TOC slot in PMC13822787.1, independent of order."""
        doi = "10.1021/acs.orglett.6c04382"
        toc = '<abstract abstract-type="toc-graphic"><graphic xlink:href="ol6c04382_0008.webp"/></abstract>'
        ga = '<abstract abstract-type="graphical"><graphic xlink:href="ol6c04382_0009.webp"/></abstract>'

        def extract(slots, requested=doi):
            """Run the JATS reader on slots with an unrelated figure outside the abstract."""
            xml = (f'<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta>'
                   f'<article-id pub-id-type="doi">{doi}</article-id>{slots}</article-meta></front>'
                   '<body><fig><graphic xlink:href="fig1.jpg"/></fig></body></article>')
            return graphical_refs(xml.encode(), requested)

        for slots in (ga + toc, toc + ga):
            self.assertEqual(extract(slots), ["ol6c04382_0008.webp"])
        self.assertEqual(extract(ga + toc, doi + "/v2"), [])
        self.assertFalse(extract(toc + toc.replace("0008", "0007")))
        self.assertFalse(extract(toc.replace("</abstract>", '<graphic xlink:href="extra.jpg"/></abstract>')))
        self.assertFalse(extract(toc.replace("toc-graphic", "ordinary")))

    def test_tcr_slot(self):
        """Match the journal, article, source, image path and summary structure together."""
        feed = "https://onlinelibrary.wiley.com/feed/15280691/most-recent"
        doi = "10.1002/tcr.70274"
        image = ("https://onlinelibrary.wiley.com/cms/asset/"
                 "32f128de-1f13-4b4f-b2d9-3ca7ed5c2ce0/tcr70274-blkfxd-0001-m.png")
        item = (ITEM.replace(DOI, doi).replace(IMAGE, image).replace("Research Article", "Review")
                .replace("European Journal of Organic Chemistry", "The Chemical Record"))
        xml = ('<rss xmlns:content="urn:content">' + item + '</rss>').encode()
        self.assertEqual(parse_feed(xml, feed, "wiley"), {doi: image})
        self.assertFalse(parse_feed(xml, FEED, "wiley"))
        for token in (b"Review", b"tcr70274", b"The Chemical Record", b"<br/>"):
            self.assertFalse(parse_feed(xml.replace(token, b"Cover"), feed, "wiley"))

    def test_chemistry_europe_directory_slots(self):
        """Verify real directory formats and reject wrong journals, assets and covers."""
        for code, number, issn, name in [
            ("cssc", "71283", "1864564X", "ChemSusChem"),
            ("cbic", "70635", "14397633", "ChemBioChem"),
            ("cmtd", "70178", "26289725", "Chemistry–Methods"),
        ]:
            feed = FEED.replace("10990690", issn)
            doi = f"10.1002/{code}.{number}"
            image = IMAGE.replace("ejoc70884", code + number)
            item = (ITEM.replace(DOI, doi).replace(IMAGE, image)
                    .replace("European Journal of Organic Chemistry", name))
            xml = ('<rss xmlns:content="urn:content">' + item + '</rss>').encode()
            self.assertEqual(parse_feed(xml, feed, "wiley"), {doi: image})
            self.assertFalse(parse_feed(xml, FEED, "wiley"))
            for token in (name.encode(), b"Research Article", (code + number).encode(), b"<br/>"):
                self.assertFalse(parse_feed(xml.replace(token, b"Cover"), feed, "wiley"))

    def test_elsevier_registered_graphic(self):
        """Crossref DOI and both PII fields must agree before looking for ga1."""
        doi = "10.1016/j.chempr.2026.103347"
        pii = "S2451929426004134"
        page = "https://linkinghub.elsevier.com/retrieve/pii/" + pii
        work = {"DOI": doi, "alternative-id": [pii], "resource": {"primary": {"URL": page}}}
        url = "https://ars.els-cdn.com/content/image/1-s2.0-" + pii + "-ga1.jpg"
        self.assertEqual(elsevier_graphic(doi, work), url)
        self.assertFalse(elsevier_graphic(doi + "/v1", work))
        for ids in ([], [pii, pii], ["S2451929426004110"], ["../bad"]):
            self.assertFalse(elsevier_graphic(doi, {**work, "alternative-id": ids}))
        self.assertFalse(elsevier_graphic(doi, {**work, "resource": {}}))
        self.assertFalse(matches_image_doi(url.replace("-ga1", "-gr1"), doi))
        self.assertFalse(matches_image_doi(url, DOI))
        graphics = []
        with patch("fetch_toc.urlopen") as fetch:
            response = fetch.return_value.__enter__.return_value
            response.read.return_value = json.dumps({"message": work}).encode()
            self.assertIn(page, crossref_article_pages(doi, graphics))
        self.assertEqual(graphics, [(url, "https://api.crossref.org/works/10.1016%2Fj.chempr.2026.103347")])

    def test_springer_subheading(self):
        """Require the article subheading, immediate figure and matching encoded DOI."""
        doi = "10.1007/s44371-026-01077-7"
        base = "https://link.springer.com/article/" + doi
        image = ("https://media.springernature.com/lw685/springer-static/image/"
                 "art%3A10.1007%2Fs44371-026-01077-7/MediaObjects/44371_2026_1077_Figa_HTML.png")
        html = (f'<meta property="og:image" content="{image}">'
                '<h3 data-test="abstract-sub-heading">Graphical Abstract</h3>'
                f'<div data-test="figure"><figure><picture><img src="{image}"></picture></figure></div>')
        self.assertEqual(springer_abstract_images(html, base, doi), [image])
        self.assertFalse(springer_abstract_images(html, base, doi + "x"))
        self.assertFalse(springer_abstract_images(html.replace("Graphical Abstract", "Figure 1"), base, doi))

    def test_independent_verification(self):
        """A cached proof survives denial, never transfers to a changed URL and expires."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cache.json"
            checked = {DOI: (IMAGE, FEED)}
            retain_recent_feed_links({}, path, date(2026, 1, 1), checked)
            retain_recent_feed_links(checked, path, date(2026, 1, 20))
            cache = verified_feed_links(path, date(2026, 1, 21))
            with patch("fetch_toc.image_access_status", return_value="http_403_challenge"):
                _, record = enrich_one(0, {"doi": DOI}, cache, checked)
                self.assertEqual(record["toc_status"], "previously_verified")
                self.assertEqual(record["toc_url"], IMAGE)
            self.assertFalse(verified_feed_links(path, date(2026, 3, 10)))
            retain_recent_feed_links({DOI: (IMAGE + "?fresh", FEED)}, path, date(2026, 1, 22))
            self.assertFalse(verified_feed_links(path, date(2026, 1, 22)))

    def test_wiley_toc_slot(self):
        """Only accept an exact-DOI research or review slot on an audited feed."""
        self.assertEqual(parse_items(ITEM), {DOI: IMAGE})
        for before, after in [("Research Article", "Cover"), ("Research Article", "Guest Editorial"),
                              ("ejoc70884", "ejoc70885"), ("blkfxd", "fig"),
                              ("<br/>", ""), ("Table of Contents", "Other"),
                              ("<img ", '<img src="other.png"/><img ')]:
            with self.subTest(after=after):
                self.assertEqual(parse_items(ITEM.replace(before, after)), {})

    def test_conflicts(self):
        """Reject mixed identifiers and distinct images for a duplicate DOI."""
        self.assertFalse(parse_items(ITEM.replace("<guid>", "<doi>10.1002/x</doi><guid>")))
        self.assertFalse(parse_items(ITEM + ITEM.replace("097009c2", "087009c2")))

    def test_cross_doi_page(self):
        """A valid graphic label on a different article must not transfer."""
        with patch("fetch_toc.urlopen") as fetch:
            response = fetch.return_value.__enter__.return_value
            response.geturl.return_value = "https://example.org/"
            response.headers = {"Content-Type": "text/html"}
            response.read.return_value = (b'<meta name="citation_doi" content="10.1002/other">'
                                          b'<img alt="Graphical abstract" src="/toc.png">')
            self.assertEqual(page_image_candidates(FEED, "wiley", DOI), [])

    def test_expiration_and_access(self):
        """Keep denial, challenge, authentication, expiry and redirects separate."""
        for code, headers, expected in [(403, {}, "http_403"), (401, {}, "authentication_required"),
                                        (403, {"cf-mitigated": "challenge"}, "http_403_challenge"),
                                        (302, {}, "redirect_error")]:
            self.assertEqual(http_status(HTTPError(IMAGE, code, "", headers, None)), expected)
        self.assertEqual(http_status(HTTPError(IMAGE + "?Expires=1", 403, "", {}, None)), "expired_url")

    def test_type_and_signature(self):
        """Reject mismatched, truncated and HTML-wrapped images."""
        self.assertFalse(image_matches_type("image/png", b"\xff\xd8\xff\xff\xd9"))
        self.assertFalse(image_matches_type("image/png", b"\x89PNG\r\n\x1a\n"))
        self.assertFalse(image_matches_type("image/svg+xml", b"<html><svg/></html>"))
        self.assertTrue(image_matches_type("image/svg+xml", b'<svg xmlns="http://www.w3.org/2000/svg"/>'))

    def test_403_survives_enrichment(self):
        """Retain a once-valid URL and its failure even if the feed is identical."""
        paper = {"doi": DOI, "toc_url": IMAGE, "toc_kind": "graphical abstract", "toc_source": FEED}
        with patch("fetch_toc.image_access_status", return_value="http_403") as check:
            _, result = enrich_one(0, paper, {}, {DOI: (IMAGE, FEED)})
            check.assert_called_once()
            self.assertEqual(result["toc_url"], IMAGE)
            self.assertEqual(result["toc_reason"], "http_403")
            self.assertEqual(result["toc_status"], "previously_verified")
            _, result = enrich_one(0, {"doi": DOI}, {}, {DOI: (IMAGE, FEED)})
            self.assertEqual(result["toc_status"], "access_denied")
            check.reset_mock()
            enrich_one(0, result, {}, {DOI: (IMAGE, FEED)})
            check.assert_not_called()
            enrich_one(0, result, {}, {DOI: (IMAGE + "?new", FEED)})
            check.assert_called_once()

    def test_retry_schedule(self):
        """Cache misses longer than network failures and rotate through untouched DOIs."""
        with patch("fetch_toc.article_pages", return_value=[]):
            _, failed = enrich_one(0, {"doi": DOI}, {}, {}, True, [], "TimeoutError")
            _, miss = enrich_one(0, {"doi": DOI}, {}, {}, True, [])
        self.assertLess(failed["toc_archive_retry"], miss["toc_archive_retry"])
        self.assertEqual(backfill_batch([failed, miss, {"doi": "10.1021/test"}]), {2})
        self.assertEqual(failed["toc_status"], "request_failed")
        self.assertEqual(miss["toc_archive_result"], "no_archive_match")

    def test_page_retry_rotation(self):
        """A cached archive miss must not suppress retries of failed landing pages."""
        start = datetime(2026, 12, 13, tzinfo=timezone.utc)
        paper = dict(doi=DOI, toc_status="access_denied", toc_checked=start.isoformat(),
                     toc_archive_result="no_archive_match",
                     toc_archive_retry=(start + timedelta(days=14)).isoformat())
        timeout = dict(paper, toc_status="request_failed")
        day1, day3 = start + timedelta(days=1), start + timedelta(days=3)
        self.assertEqual(page_retry_batch([paper, timeout], set(), {}, day1), {1})
        self.assertEqual(page_retry_batch([paper], set(), {}, day3), {0})
        self.assertFalse(page_retry_batch([paper], set(), {DOI: (IMAGE, FEED)}, day3))
        self.assertFalse(page_retry_batch([paper], {0}, {}, day3))
        self.assertEqual(len(page_retry_batch([timeout] * 70, set(), {}, day3)), 10)
        self.assertEqual(len(page_retry_batch([timeout] * 70, set(range(58)), {}, day3)), 2)
        for extra in (dict(toc_url=IMAGE), dict(toc_status="not_found"),
                      dict(toc_archive_error="TimeoutError"), dict(toc_denied_link="fingerprint"),
                      dict(toc_page_failures=2), dict(toc_checked="invalid")):
            self.assertFalse(page_retry_batch([dict(paper, **extra)], set(), {}, day3))

    def test_page_only_retry(self):
        """Recheck an article without repeating PMC, clearing failures on success."""
        paper = dict(doi=DOI, toc_url="", toc_status="request_failed",
                     toc_archive_result="no_archive_match", toc_archive_retry="2026-12-27")
        with patch("fetch_toc.archive_graphics") as archive, \
                patch("fetch_toc.article_pages", return_value=[FEED]), \
                patch("fetch_toc.page_image_candidates") as page, \
                patch("fetch_toc.image_access_status", return_value="verified"):
            page.side_effect = HTTPError(FEED, 404, "", {}, None)
            _, failed = enrich_one(0, paper, {}, {}, retry_page=True)
            self.assertEqual(failed["toc_status"], "request_failed")
            self.assertEqual(failed["toc_page_failures"], 2)
            self.assertEqual(failed["toc_archive_retry"], paper["toc_archive_retry"])
            page.side_effect = None
            page.return_value = [IMAGE]
            _, success = enrich_one(0, failed, {}, {}, retry_page=True)
            self.assertEqual(success["toc_url"], IMAGE)
            self.assertNotIn("toc_page_failures", success)
            archive.assert_not_called()

    def test_retry_delays(self):
        """Retry transient archive failures twice and never retry 403."""
        with patch("archive_toc.time.sleep") as sleep, patch("archive_toc.urlopen", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                get_bytes(FEED, 100)
            self.assertEqual([c.args[0] for c in sleep.call_args_list], [1, 2])
        with patch("archive_toc.urlopen", side_effect=HTTPError(FEED, 403, "", {}, None)) as request:
            with self.assertRaises(HTTPError):
                get_bytes(FEED, 100)
            request.assert_called_once()

    def test_pmc_version(self):
        """Reject incomplete batches and select only the current version of the same DOI."""
        records = [{"requested-id": DOI, "doi": DOI, "pmcid": "PMC42", "versions": [
            {"pmcid": "PMC42.1", "doi": DOI, "current": False},
            {"pmcid": "PMC42.2", "doi": DOI, "current": True}]}]
        read = lambda url, limit: json.dumps({"records": records})
        self.assertEqual(current_versions([DOI], read), {DOI: "PMC42.2"})
        with self.assertRaises(ValueError):
            current_versions([DOI, "10.1021/test"], read)

    def test_manifest(self):
        """Verify XML provenance, permission, version and checksum before linking."""
        xml = f"""<article><front><article-meta><article-id pub-id-type="doi">{DOI}</article-id>
        <abstract abstract-type="graphical"><graphic href="summary.webp"/></abstract>
        </article-meta></front></article>""".encode()
        digest = hashlib.md5(b"sample", usedforsecurity=False).hexdigest()
        meta = {"pmcid": "PMC42", "version": 2, "doi": DOI, "is_pmc_openaccess": True,
                "is_retracted": False, "media_urls": ["s3://pmc-oa-opendata/PMC42.2/summary.webp?md5=" + digest]}

        def read(url, limit):
            """Return a bounded mock response for the requested metadata, XML or image URL."""
            if url.endswith(".json"):
                return json.dumps(meta).encode()[:limit]
            return xml if url.endswith(".xml") else b"sample"

        result = open_graphics(DOI, "PMC42.2", read, graphical_refs)
        self.assertIn("version=2", result[0][0])
        meta["is_retracted"] = True
        self.assertFalse(open_graphics(DOI, "PMC42.2", read, graphical_refs))
        meta["is_retracted"] = False
        meta["media_urls"][0] += "0"
        with self.assertRaises(ValueError):
            open_graphics(DOI, "PMC42.2", read, graphical_refs)

    def test_bad_manifest_never_downgrades(self):
        """A checksum failure cannot fall back to a less strict media source."""
        rows = [{"doi": DOI, "version": "PMC42.2"}]
        with patch("archive_toc.open_graphics", side_effect=ValueError("checksum mismatch")), \
                patch("archive_toc.europe_graphics") as fallback:
            with self.assertRaises(ValueError):
                archive_graphics(DOI, rows)
            fallback.assert_not_called()

    def test_cache_and_integrity(self):
        """Expire only feed candidates, while rejecting paper or verified-image loss."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "cache.json"
            retain_recent_feed_links({DOI: (IMAGE, FEED)}, path, date(2026, 1, 1))
            self.assertIn(DOI, retain_recent_feed_links({}, path, date(2026, 1, 20)))
            self.assertFalse(retain_recent_feed_links({}, path, date(2026, 4, 1)))
        paper = {"doi": DOI, "toc_url": IMAGE, "toc_kind": "graphical abstract"}
        for updated in [[], [dict(paper, toc_url="")], [paper, paper], [dict(paper, doi="10.1002/different")]]:
            with self.assertRaises(ValueError):
                check_archive([paper], updated, {})


if __name__ == "__main__":
    unittest.main()
