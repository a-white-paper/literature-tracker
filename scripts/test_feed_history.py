"""TOC regressions based on public feed and publisher structures from December 2026."""
from datetime import datetime, timezone
from urllib.parse import parse_qs
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from feed_history import history_feed, history_index, issue_feed, stream_matches, stream_query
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

    def test_old_window(self):
        """Rotate single bounded samples without sending titles, DOIs or future dates."""
        wanted = {DOI: {"date": "2026-10-01"}, "other": {"date": "2026-10-09"},
                  "future": {"date": "2027-01-01"}, "bad": {"date": "unknown"}}
        dates = set()
        for day in (15, 16):
            now = datetime(2026, 12, day, tzinfo=timezone.utc)
            query = parse_qs(stream_query(history_feed(DOI), wanted, now))
            self.assertNotIn("newerThan", query)
            self.assertNotIn(DOI, str(query))
            self.assertEqual(query["count"], ["50"])
            stamp = int(query["continuation"][0]) / 1000
            dates.add(datetime.fromtimestamp(stamp, timezone.utc).date().isoformat())
            late = stream_query(history_feed(DOI), wanted, now.replace(hour=12))
            self.assertNotIn("continuation", late)
        self.assertEqual(dates, {"2026-10-04", "2026-10-12"})

    def test_applied_catalysis(self):
        """Route only the ACS Applied Catalysis DOI prefix to the aacabd feed."""
        doi = "10.1021/acsappcat.6c00182"
        feed = history_feed(doi)
        self.assertEqual(feed, "https://pubs.acs.org/rss/aacabd/asap.xml")
        self.assertNotEqual(feed, history_feed("10.1021/acscatal.6c06766"))
        self.assertFalse(history_feed("10.1021/acsappcat.6c00182.s001"))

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

    def test_direct_priority_and_limits(self):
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
