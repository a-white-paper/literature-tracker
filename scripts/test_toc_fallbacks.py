"""Test independent recovery and local public image cache policies."""
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from local_toc import select_papers, inspect_one
from fetch_toc import backup_batch, collect_backups
from toc_pack import build_pack, packable, public_lifetime

DOI = "10.1002/cmtd.70171"
URL = ("https://chemistry-europe.onlinelibrary.wiley.com/cms/asset/"
       "78790373-8005-4b05-b8ba-331ae7ca2f41/cmtd70171-blkfxd-0001-m.png")
PAPER = dict(doi=DOI, toc_url=URL, toc_kind="graphical abstract", toc_source="rss",
             toc_status="previously_verified", toc_reason="http_403_challenge")
ALT = "https://europepmc.org/api/fulltextRepo?pmcId=PMC123&fileName=ga.webp"


class FallbackTests(unittest.TestCase):
    """Check both the candidate eligibility rules and the actual write paths."""

    def test_indexed_selection(self):
        """Filter invalid URLs, old evidence and missing sources before applying a limit."""
        empty = {"doi": DOI.upper(), "toc_url": ""}
        other = "10.1002/cmtd.70172"
        valid = dict(image=URL, source="feed", evidence_version=2)
        for bad in ({}, dict(valid, evidence_version=1), dict(valid, source=""),
                    dict(valid, image="https://example.org/img.png")):
            cache = {DOI: valid, other: bad}
            papers = [{"doi": other}, PAPER, empty]
            self.assertEqual(select_papers(papers, cache, False, 1, "", True), [empty])
            self.assertEqual(select_papers(papers, cache, False, None, other, True), [])

    def test_indexed_denial(self):
        """A denied image must not trigger a separate article-page request."""
        record = {"doi": DOI}
        cache = {DOI: dict(image=URL, source="feed", evidence_version=2)}
        blocked = set()
        with patch("local_toc.browser_request", return_value={"status": "blocked"}) as request:
            inspect_one(record, cache, request, blocked)
            inspect_one(record, cache, request, blocked)
            request.assert_called_once_with("image", URL)

    def test_public_cache(self):
        """Only a positive public remaining lifetime is valid, with an upper bound."""
        self.assertEqual(public_lifetime("public, max-age=31536000", "0"), 30 * 86400)
        self.assertEqual(public_lifetime("PUBLIC, max-age=80", "50"), 30)
        for header in ("private", "no-store", "no-cache", "must-revalidate", "max-age=800"):
            self.assertEqual(public_lifetime("public, max-age=90, " + header, "0"), 0)
        self.assertFalse(public_lifetime("public, max-age=20", "80"))
        self.assertFalse(public_lifetime("max-age=100", "0"))
        self.assertFalse(public_lifetime("public, max-age=100", "unknown"))

    def test_local_selection(self):
        """Allow previously verified exact public Wiley URLs only."""
        self.assertTrue(packable(PAPER))
        for change in (dict(toc_kind="figure"), dict(toc_url=URL + "?token=123"),
                       dict(toc_source=""), dict(toc_url=ALT), dict(doi="10.1021/other")):
            self.assertFalse(packable(dict(PAPER, **change)))

    def test_verified_only(self):
        """No credentials, blocked results or failed signature checks enter a pack."""
        def run(selected, cache, verify, collect):
            """Simulate the isolated worker and subsequent verifier."""
            collect(URL, dict(status="decoded", mime="image/png", data="AAAA",
                              cacheControl="public, max-age=90"))
            return [dict(doi=DOI, image=URL, status=status, sha256="digest")]

        with patch("toc_pack.run_browser", side_effect=run):
            for status in ("blocked", "invalid_image"):
                self.assertFalse(build_pack([PAPER])["records"])
            status = "verified"
            self.assertEqual(build_pack([PAPER])["records"][0]["image"], URL)

    def test_rotation(self):
        """Give Wiley priority, then cover other hosts without competing with missing DOIs."""
        now = datetime.now(timezone.utc)
        other = dict(PAPER, doi="10.1021/other", toc_url="https://example.org/a.png")
        group = [other, PAPER, dict(PAPER, toc_backup_url=ALT), dict(PAPER, toc_url=""),
                 dict(PAPER, toc_url=ALT), dict(PAPER, toc_backup_retry=(now + timedelta(days=1)).isoformat())]
        self.assertEqual(backup_batch(group, 1, now), [1])
        self.assertEqual(backup_batch(group, 12, now), [1, 0])
        self.assertEqual(backup_batch([other, dict(PAPER, toc_backup_scanned=now.isoformat())], 1, now), [0])

    def test_backup(self):
        """A primary's status, URL and original schedule survive all backup outcomes."""
        with patch("fetch_toc.prepare_archive_rows", return_value=({DOI: [{}]}, {})), \
                patch("fetch_toc.archive_graphics", return_value=[(ALT, "xml")]), \
                patch("fetch_toc.image_access_status") as check:
            for status in ("verified", "http_403", "invalid_image_response"):
                check.return_value = status
                item = dict(PAPER, toc_archive_retry="2027-01-01")
                original = item.copy()
                collect_backups([item])
                self.assertTrue(original.items() <= item.items())
                self.assertEqual(item.get("toc_backup_url"), ALT if status == "verified" else None)
                self.assertEqual(backup_batch([item]), [])
            check.reset_mock()
            item = dict(PAPER)
            collect_backups([item, dict(PAPER, doi="10.1002/other.1", toc_url=ALT)])
            self.assertNotIn("toc_backup_url", item)
            check.assert_not_called()

    def test_no_backup(self):
        """Archive misses should rotate even when the primary works."""
        with patch("fetch_toc.prepare_archive_rows", return_value=({DOI: []}, {})), \
                patch("fetch_toc.image_access_status") as check:
            item = dict(PAPER, toc_status="verified")
            collect_backups([item])
            self.assertEqual(item["toc_backup_result"], "no_archive_match")
            self.assertEqual(backup_batch([item]), [])
            check.assert_not_called()
