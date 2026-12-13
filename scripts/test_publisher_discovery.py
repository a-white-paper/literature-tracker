"""Regression tests for publisher-feed discovery and archive preservation."""
import unittest
from datetime import date

from discover_publisher_papers import parse_candidates, merge_candidates


class DiscoveryTests(unittest.TestCase):
    def test_recent_relevant_and_duplicate(self):
        """Check recent relevant and duplicate."""
        raw = b"""<rss><channel>
        <item><title>Photoredox radical coupling for organic synthesis</title>
        <guid>10.1021/acs.orglett.6c00001</guid><pubDate>Fri, 11 Dec 2026 12:00:00 GMT</pubDate>
        <description><![CDATA[<p>Selective alkylation and cross-coupling.</p>]]></description></item>
        <item><title>Photocatalytic degradation for wastewater treatment</title>
        <guid>10.1021/acs.orglett.6c00002</guid><pubDate>Fri, 11 Dec 2026 12:00:00 GMT</pubDate></item>
        <item><title>Photoredox cross-coupling</title><guid>10.1021/acs.orglett.6c00003</guid>
        <pubDate>Fri, 11 Sep 2026 12:00:00 GMT</pubDate></item>
        <item><title>Correction: Photoredox cross-coupling</title><guid>10.1021/acs.orglett.6c00004</guid>
        <pubDate>Fri, 11 Dec 2026 12:00:00 GMT</pubDate></item>
        </channel></rss>"""
        rows = parse_candidates(raw, "acs", "Organic Letters", "feed", date(2026, 12, 13))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["abstract"], "Selective alkylation and cross-coupling.")
        papers, added = merge_candidates([], rows)
        self.assertEqual(len(added), 1)
        self.assertRegex(added[0]["added_at"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertIn("Photocatalysis", added[0]["tags"])
        old = dict(papers[0], toc_url="old-image", title_zh="existing")
        merged, added = merge_candidates([old], rows)
        self.assertEqual(merged, [old])
        self.assertFalse(added)

    def test_missing_date_and_conflicting_publisher(self):
        """Check missing date and conflicting publisher."""
        raw = b"""<rss><channel><item><title>Photoredox coupling</title>
        <guid>10.1021/test.1</guid></item><item><title>Photoredox coupling</title>
        <guid>10.1002/test.2</guid><pubDate>2026-12-11</pubDate></item></channel></rss>"""
        self.assertEqual(parse_candidates(raw, "acs", "Organic Letters", "feed", date(2026,12,13)), [])


if __name__ == "__main__":
    unittest.main()
