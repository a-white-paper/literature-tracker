"""Check staggered archive retries and registered, version-specific publisher routes."""
from datetime import datetime, timedelta, timezone
import unittest

from fetch_toc import archive_delay, spread_previous_misses
from local_toc import from_page, select_papers
from toc_pages import article_url


class ScheduleTests(unittest.TestCase):
    """Protect manual timing choices and separate transport errors from normal misses."""

    def test_spread(self):
        """Spread legacy misses reproducibly, never postponing a scheduled check."""
        today = datetime(2026, 12, 13, tzinfo=timezone.utc)
        records = [dict(doi=f"10.1021/jacs.6c{n}", toc_archive_result="no_archive_match",
                        toc_archive_checked=today.isoformat(),
                        toc_archive_retry=(today + timedelta(days=14)).isoformat()) for n in range(150)]
        spread_previous_misses(records)
        retries = [p["toc_archive_retry"] for p in records]
        self.assertEqual(len(set(retries)), 15)
        self.assertTrue(all(7 <= (datetime.fromisoformat(d)-today).days <= 14 for d in retries))
        spread_previous_misses(records)
        self.assertEqual(retries, [p["toc_archive_retry"] for p in records])
        self.assertEqual([archive_delay("10.1021/jacs.6c1", n).days for n in range(1, 6)], [1, 2, 4, 7, 7])

    def test_exclusions(self):
        """Keep failure backoff, existing TOCs and invalid timestamps unchanged."""
        record = dict(doi="10.1002/adsc.70783", toc_archive_result="no_archive_match",
                      toc_archive_checked="2026-12-13T00:00:00+00:00",
                      toc_archive_retry="2026-12-27T00:00:00+00:00")
        rows = [dict(record, **change) for change in [
            {"toc_url": "stored"}, {"toc_archive_checked": "bad"}, {"toc_archive_error": "TimeoutError"},
            {"toc_archive_failures": 1}, {"toc_archive_retry": "2026-12-16T00:00:00+00:00"}]]
        copy = [dict(r) for r in rows]
        spread_previous_misses(rows)
        self.assertEqual(rows, copy)


class ArticleTests(unittest.TestCase):
    """Accept one explicit graphic from the correct publisher and article version."""

    def test_chemrxiv_version(self):
        """Fail closed on another version, host, numbered figure or invalid DOI."""
        doi = "10.26434/chemrxiv.15013795/v1"
        page = article_url(doi)
        self.assertEqual(page, "https://chemrxiv.org/doi/full/" + doi)
        image = "https://chemrxiv.org/content/asset.png"
        markup = f'<meta name="citation_doi" content="{doi}"><img alt="Graphical Abstract" src="{image}">'
        self.assertEqual(from_page(markup, page, doi), image)
        for bad in [markup.replace("/v1", "/v2"), markup.replace("https://chemrxiv.org", "https://pubs.acs.org"),
                    markup.replace("Graphical Abstract", "Figure 1")]:
            self.assertFalse(from_page(bad, page, doi))
        self.assertFalse(article_url(doi + "?version=2"))

    def test_journals(self):
        """Keep exact article numbers and report unsupported papers instead of skipping them."""
        self.assertEqual(article_url("10.3390/catal16121102"), "https://www.mdpi.com/2073-4344/16/12/1102")
        self.assertEqual(article_url("10.1039/d6cc06100a"), "https://pubs.rsc.org/CC/article-lookup/doi/10.1039/D6CC06100A")
        self.assertEqual(article_url("10.21203/rs.3.rs-11778774/v1"),
                         "https://www.researchsquare.com/article/rs-11778774/v1")
        self.assertFalse(article_url("10.1002/../evil.org"))
        rows = [{"doi": "10.9999/unknown"}]
        self.assertEqual(select_papers(rows, {}, False, None, None), rows)
