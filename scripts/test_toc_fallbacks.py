"""Test independent recovery and local public image cache policies."""
from datetime import datetime, timedelta, timezone
import unittest
from unittest.mock import patch

from local_toc import select_papers, inspect_one
from fetch_toc import backup_batch, collect_backups, backfill_batch, enrich_one, page_retry_batch
from toc_pack import build_pack, packable, public_lifetime

DOI = "10.1002/cmtd.70171"
URL = ("https://chemistry-europe.onlinelibrary.wiley.com/cms/asset/"
       "78790373-8005-4b05-b8ba-331ae7ca2f41/cmtd70171-blkfxd-0001-m.png")
PAPER = dict(doi=DOI, toc_url=URL, toc_kind="graphical abstract", toc_source="rss",
             toc_status="previously_verified", toc_reason="http_403_challenge")
ALT = "https://europepmc.org/api/fulltextRepo?pmcId=PMC123&fileName=ga.webp"


class FallbackTests(unittest.TestCase):
    """Check both the candidate eligibility rules and the actual write paths."""

    def test_spread_denied_publishers(self):
        """Preserve oldest deadlines per registrant and do not consume the archive budget."""
        now = datetime(2026, 12, 16, tzinfo=timezone.utc)
        records = [dict(doi=f"10.26434/chemrxiv.{i}/v1", toc_status="access_denied",
                        toc_archive_result="no_archive_match",
                        toc_checked=(now - timedelta(days=4, minutes=20-i)).isoformat())
                   for i in range(15)]
        records[12]["doi"] = "10.1021/acs.joc.6c02226"
        records[13]["doi"] = "10.1002/adsc.70888"
        records[14]["toc_checked"] = now.isoformat()
        self.assertEqual(page_retry_batch(records, set(), {}, now), set(range(8)) | {12, 13})
        self.assertEqual(page_retry_batch(records, set(range(20, 78)), {}, now), {0, 12})
        self.assertEqual(page_retry_batch(records, set(range(20, 80)), {}, now), set())
        self.assertEqual(page_retry_batch(records[:12], set(), {}, now), set(range(10)))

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

    def test_archive_format_rotation(self):
        """Queue a failed XML-era JPG once and promote only a verified replacement."""
        now = datetime.now(timezone.utc)
        item = dict(PAPER, toc_url=ALT.replace("webp", "jpg"), toc_status="verified",
                    toc_source="https://www.ebi.ac.uk/europepmc/webservices/rest/PMC123/fullTextXML",
                    toc_checked=(now - timedelta(days=2)).isoformat(), toc_archive_retry=(now + timedelta(days=9)).isoformat())
        item.pop("toc_reason")
        with patch("fetch_toc.image_access_status", return_value="http_500"), \
                patch("fetch_toc.archive_graphics") as archive:
            _, failed = enrich_one(0, item, {}, {})
            self.assertEqual(failed["toc_url"], item["toc_url"])
            self.assertEqual(backfill_batch([failed]), {0})
            archive.assert_not_called()
            archive.return_value = []
            _, absent = enrich_one(0, failed, {}, {}, backfill=True, archive_rows=[])
            self.assertEqual(backfill_batch([absent]), set())
            _, held = enrich_one(0, absent, {}, {})
            self.assertEqual(held["toc_archive_retry"], absent["toc_archive_retry"])
        with patch("fetch_toc.archive_graphics", return_value=[(ALT, "manifest")]), \
                patch("fetch_toc.image_access_status", side_effect=["http_500", "verified"]):
            _, fixed = enrich_one(0, failed, {}, {}, backfill=True, archive_rows=[{}])
            self.assertEqual(fixed["toc_url"], ALT)
            self.assertEqual(fixed["toc_previous_url"], item["toc_url"])
            self.assertEqual(fixed["toc_previous_reason"], "http_500")
            self.assertNotIn("toc_reason", fixed)

    def test_archive_denial(self):
        """Do not accelerate retries in response to a challenge."""
        item = dict(PAPER, toc_url=ALT, toc_status="verified", toc_archive_retry="2030-01-01")
        with patch("fetch_toc.image_access_status", return_value="http_403_challenge"):
            _, result = enrich_one(0, item, {}, {})
            self.assertEqual(result["toc_archive_retry"], item["toc_archive_retry"])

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
