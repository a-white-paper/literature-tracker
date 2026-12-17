"""TOC regressions based on public feed and publisher structures from December 2026."""
from datetime import datetime, timezone
from urllib.parse import parse_qs
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from feed_history import crawl_range, history_feed, history_index, issue_feed, issue_query, issue_registry, stream_matches, stream_query
from fetch_toc import extract_toc_for_paper
from publisher_toc import springer_abstract_images

DOI = "10.1021/jacs.6c16934"
LINK = "https://pubs.acs.org/jacsat/article/doi/" + DOI + "/5487983/article"
ASSET = ("https://acs.silverchair-cdn.com/acs/content_public/journal/jacsat/pap/"
         "10.1021_jacs.6c16934/1/ja6c16934_0015.png?Expires=2147483647&Signature=example")


def example(doi=DOI, link=LINK, image=ASSET):
    """Return a minimal stream record for the publisher, link and asset under test."""
    return {"origin": {"streamId": "feed/" + history_feed(doi)}, "originId": link,
            "alternate": [{"href": link}], "summary": {"content": f'<img src="{image}">'}}


class HistoricalFeedTests(unittest.TestCase):
    """Keep journal sources, article links, and asset identities bound together."""

    def test_archive_sampling(self):
        """Sample older feeds without pagination, identifiers or authentication."""
        wanted = {DOI: {"date": "2026-10-01"}}
        for day, hour, rank in [(16, 0, "oldest"), (15, 0, "engagement"), (16, 12, None)]:
            now = datetime(2026, 12, day, hour, tzinfo=timezone.utc)
            query = parse_qs(stream_query(history_feed(DOI), wanted, now))
            self.assertEqual(query.get("ranked", [None])[0], rank)
            self.assertNotIn("continuation", query)
            if rank == "oldest":
                self.assertEqual(int(query["newerThan"][0]), int(now.timestamp() - 30 * 86400) * 1000)
            else:
                self.assertNotIn("newerThan", query)
            self.assertNotIn(DOI, str(query))

    def test_crawl_range(self):
        """Invalid tracking dates must not discard valid entries or log article content."""
        rows = [None, {"crawled": "not a time"}, {"crawled": 10**300}, {"crawled": -1}]
        self.assertEqual(crawl_range(rows), "unknown")
        stamps = [int(datetime(2026, 12, n, tzinfo=timezone.utc).timestamp() * 1000) for n in (9, 2)]
        self.assertEqual(crawl_range(rows + [{"crawled": v} for v in stamps]), "2026-12-02 to 2026-12-09")

    def test_issue_dates(self):
        """Use different samples for delayed ACS issues without pagination."""
        feed = issue_feed(DOI)
        now = datetime(2026, 12, 16, tzinfo=timezone.utc)
        early = parse_qs(issue_query(feed, now))
        late = parse_qs(issue_query(feed, now.replace(hour=12)))
        self.assertEqual(early["streamId"], late["streamId"])
        self.assertEqual(early["ranked"], ["oldest"])
        self.assertIn("newerThan", early)
        self.assertNotIn("newerThan", late)
        self.assertNotIn("continuation", early)

    def test_issue_window(self):
        """Prefer an in-range print date for only the journal with the unresolved DOI."""
        feed = issue_feed(DOI)
        moment = datetime(2026, 12, 17, 14, tzinfo=timezone.utc)
        issue = datetime(2026, 11, 25, tzinfo=timezone.utc)
        invalid = [moment.date(), moment.replace(month=10).date()]
        self.assertNotIn("newerThan", parse_qs(issue_query(feed, moment, invalid)))
        query = parse_qs(issue_query(feed, moment, [issue.date(), *invalid]))
        self.assertEqual(query["newerThan"], [str(int(issue.timestamp() * 1000))])
        self.assertNotIn("continuation", query)
        self.assertEqual(query["count"], ["50"])

    def test_print_date_evidence(self):
        """Partial, invalid or ambiguous dates cannot displace a usable issue window."""
        link = "https://pubs.acs.org/jacsat/article/148/46/50331/5468934/All-Visible"
        valid = {"DOI": DOI, "resource": {"primary": {"URL": link}}}
        with patch("feed_history.urlopen") as fetch:
            read = fetch.return_value.__enter__.return_value.read
            for parts in [[[2026, 11, 25]], [[2026, 11]], [[2026, 2, 31]], None, [[True, 1, 1]]]:
                row = {**valid, "published-print": {"date-parts": parts}}
                read.return_value = json.dumps({"message": {"items": [row]}}).encode()
                dates = {}
                self.assertEqual(issue_registry({DOI}, dates=dates), {link: DOI})
                self.assertEqual(dates, {DOI: datetime(2026, 11, 25).date()} if parts == [[2026, 11, 25]] else {})

    def test_issue_registry(self):
        """Reject foreign hosts, conflicting DOI bindings and wrong journal paths."""
        link = "https://pubs.acs.org/jacsat/article/148/46/50331/5468934/All-Visible"
        other = "10.1021/jacs.6c14547"
        valid = {"DOI": DOI, "resource": {"primary": {"URL": link}}}
        with patch("feed_history.urlopen") as fetch:
            read = fetch.return_value.__enter__.return_value.read
            for rows, expected in [
                ([valid], {link: DOI}),
                ([valid, dict(valid, DOI=other)], {}),
                ([dict(valid, DOI="10.1021/acs.joc.6c02226")], {}),
                ([dict(valid, resource={"primary": {"URL": link.replace("pubs.acs.org", "example.org")}})], {}),
            ]:
                read.return_value = json.dumps({"message": {"items": rows}}).encode()
                self.assertEqual(issue_registry({DOI, other, "10.1021/acs.joc.6c02226"}), expected)
            fetch.side_effect = TimeoutError()
            self.assertFalse(issue_registry({DOI}))

    def test_numbered_issue(self):
        """Bind a numbered article to the registered link, DOI and issue simultaneously."""
        link = "https://pubs.acs.org/jacsat/article/148/46/50331/5468934/All-Visible"
        image = ASSET.replace("/pap/", "/148/46/")
        item = example(link=link, image=image)
        feed = issue_feed(DOI)
        item["origin"]["streamId"] = "feed/" + feed
        good = {link: DOI}
        self.assertEqual(stream_matches([item], feed, {DOI}, good), {DOI: (image, feed)})
        self.assertFalse(stream_matches([item], feed, {DOI}))
        for broken in [image.replace("/46/", "/45/"), image.replace("16934", "16931")]:
            bad = dict(item, summary={"content": f'<img src="{broken}">'})
            self.assertFalse(stream_matches([bad], feed, {DOI}, good))

    def test_issue_source(self):
        """An issue copy must match both the journal stream and the article identity."""
        feed = issue_feed(DOI)
        self.assertEqual(feed, "https://pubs.acs.org/rss/jacsat/currentIssue.xml")
        item = example()
        item["origin"]["streamId"] = "feed/" + feed
        self.assertEqual(stream_matches([item], feed, {DOI}), {DOI: (ASSET, feed)})
        self.assertFalse(stream_matches([item], history_feed(DOI), {DOI}))
        wrong = feed.replace("jacsat", "joceah")
        item["origin"]["streamId"] = "feed/" + wrong
        self.assertFalse(stream_matches([item], wrong, {DOI}))
        self.assertFalse(issue_feed("10.1002/anie.1234567"))

    def test_acs_identity(self):
        """Reject incidental DOI mentions, competing links and images from other papers."""
        feed = history_feed(DOI)
        good = example()
        self.assertTrue(feed)
        self.assertEqual(stream_matches([good], feed, {DOI}), {DOI: (ASSET, feed)})
        for bad in [
            dict(good, title="Front Cover"), dict(good, alternate=[]),
            dict(good, origin={"streamId": "feed/https://example.org"}),
            dict(good, originId=LINK + "/another"),
            example(link=LINK.replace(DOI, DOI + "a")),
            example(image=ASSET.replace("16934", "10000")),
            example(image=ASSET.replace("jacsat", "orlef7")),
            example(image=ASSET.replace("acs.silverchair-cdn.com", "example.org")),
            dict(good, summary={"content": f'<img src="{ASSET}"><img src="/other.jpg">'}),
            dict(good, summary={"content": DOI}, visual={"url": ASSET}),
            None,
        ]:
            self.assertFalse(stream_matches([bad], feed, {DOI}))
        self.assertFalse(stream_matches([good, example(image=ASSET + "2")], feed, {DOI}))

    def test_wiley_slots(self):
        """Require an eligible type, exact asset number, and a complete ChemElectroChem slot."""
        for code, number, host, slot in [
            ("ajoc", "70586", "aces.onlinelibrary.wiley.com", "gra"),
            ("aoc", "70697", "onlinelibrary.wiley.com", "toc"),
            ("celc", "70320", "chemistry-europe.onlinelibrary.wiley.com", "blkfxd"),
        ]:
            doi = f"10.1002/{code}.{number}"
            feed = history_feed(doi)
            image = (f"https://{host}/cms/asset/0f3013fb-58dc-4d02-a0fb-65d7acf6f66e/"
                     f"{code}{number}-{slot}-0001-m.png")
            link = f"https://{host}/doi/{doi}?af=R"
            item = example(doi, link, image)
            content = item.pop("summary")["content"] + "<p>Brief</p><br><p>Abstract</p>"
            item.update(originId=doi, keywords=["Research Article"], content={"content": content})
            self.assertEqual(stream_matches([item], feed, {doi}), {doi: (image, feed)})
            for bad in [dict(item, keywords=["Cover"]), dict(item, originId="10.1002/ejoc.70989"),
                        dict(item, content={"content": content.replace(number, "00000")}),
                        dict(item, content={"content": content.replace(slot, "fig")})]:
                self.assertFalse(stream_matches([bad], feed, {doi}))
            if code == "celc":
                item["content"]["content"] = content.split("<br>")[0]
                self.assertFalse(stream_matches([item], feed, {doi}))

    @patch("feed_history.issue_registry", return_value={})
    def test_direct_priority_and_limits(self, registry):
        """Do not fetch resolved papers, override direct feeds or retry rate limits."""
        paper = {"doi": DOI}
        with patch("feed_history.urlopen", side_effect=HTTPError(LINK, 429, "", {}, None)) as read:
            self.assertFalse(history_index([paper], {DOI: (ASSET, LINK)}))
            self.assertFalse(history_index([dict(paper, toc_url=ASSET)], {}))
            read.assert_not_called()
            self.assertFalse(history_index([paper, {"doi": "10.1002/ajoc.70586"}], {}))
            read.assert_called_once()

    def test_abstract_slot(self):
        """Reject an ordinary numbered figure, another DOI and a social-only preview."""
        doi = "10.1007/s40820-026-02359-6"
        link = "https://link.springer.com/article/" + doi
        image = ("https://media.springernature.com/lw685/springer-static/image/"
                 "art%3A10.1007%2Fs40820-026-02359-6/MediaObjects/40820_2026_2359_Figa_HTML.png")
        section = ('<section data-title="Abstract"><h2>Abstract</h2><p>Text</p>'
                   f'<div data-test="figure"><figure><img src="{image}"></figure></div></section>')
        self.assertEqual(springer_abstract_images(section, link, doi), [image])
        for bad in [section.replace("Figa", "Fig1"), section.replace("Abstract", "Body"),
                    section.replace("02359", "02360"), section + section,
                    f'<meta property="og:image" content="{image}">']:
            self.assertFalse(springer_abstract_images(bad, link, doi))

    def test_waiting_page(self):
        """Treat an explicit HTTP 200 interstitial as blocked, not a missing graphic."""
        link = "https://www.thieme-connect.de/DOI/DOI?10.1055/a-3007-1873"
        with patch("fetch_toc.article_pages", return_value=[link]), patch("fetch_toc.urlopen") as fetch:
            response = fetch.return_value.__enter__.return_value
            response.geturl.return_value = link
            response.headers = {"Content-Type": "text/html"}
            response.read.return_value = b"This process is protecting Thieme-Connect from malicious requests"
            info = {}
            extract_toc_for_paper({"doi": "10.1055/a-3007-1873"}, {}, {}, info)
            self.assertEqual(info["toc_status"], "access_denied")
            self.assertEqual(info["toc_reason"], "PublisherChallenge")
