"""Validate historical sources and prevent PDF previews from bypassing TOC checks."""
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from feed_history import history_feed, journal_feed, stream_matches
from toc_pdf import LABEL, inspect_pdf, match_document, open_locations, run

DOI = "10.26434/chemrxiv.15013795/v1"
TITLE = "A reproducible test for isolated graphical abstracts"
PAPER = {DOI: {"doi": DOI, "title": TITLE}}
PDF = "https://chemrxiv.org/doi/pdf/" + DOI


class SourceTests(unittest.TestCase):
    """A match in a citation or cover description is insufficient."""

    def test_wiley(self):
        """Recognize the alternate ChemSusChem journal stream but reject another ISSN or cover."""
        doi = "10.1002/cssc.71237"
        host = "https://chemistry-europe.onlinelibrary.wiley.com"
        feed = journal_feed(doi)
        self.assertEqual(feed, host + "/feed/1864564x/most-recent")
        image = host + "/cms/asset/50fa7f60-7268-4833-88af-4b9d3c0aedd3/cssc71237-blkfxd-0001-m.png"
        item = {"origin": {"streamId": "feed/" + feed}, "originId": doi, "keywords": ["Research Article"],
                "alternate": [{"href": host + "/doi/" + doi + "?af=R"}],
                "content": {"content": f'<img src="{image}"><p>TOC</p><br><p>Abstract</p>'}}
        self.assertEqual(stream_matches([item], feed, {doi}), {doi: (image, feed)})
        self.assertFalse(stream_matches([dict(item, keywords=["Cover"])], feed, {doi}))
        other = feed.replace("1864564x", "10990690")
        item["origin"]["streamId"] = "feed/" + other
        self.assertFalse(stream_matches([item], other, {doi}))

    def test_rsc(self):
        """Require matching article, journal code and GA filename in a real RSC feed format."""
        doi = "10.1039/d6gc05255j"
        feed = history_feed(doi)
        link = "https://pubs.rsc.org/gc/article/doi/" + doi + "/1391497/Unveiling"
        url = ("https://rscj.silverchair-cdn.com/rscj/content_public/journal/gc/pap/"
               "10.1039_d6gc05255j/1/m_d6gc05255j-ga.png")
        row = {"origin": {"streamId": "feed/" + feed}, "originId": link, "alternate": [{"href": link}],
               "summary": {"content": f'<img src="{url}">'}}
        self.assertEqual(stream_matches([row], feed, {doi}), {doi: (url, feed)})
        for bad in [url.replace("-ga.", "-fig1."), url.replace("gc05255", "gc09999"),
                    url.replace("journal/gc", "journal/cc")]:
            self.assertFalse(stream_matches([dict(row, summary={"content": f'<img src="{bad}">'})], feed, {doi}))


class PdfTests(unittest.TestCase):
    """Keep document matching, preview storage and publishing separate."""

    def test_locations(self):
        """Discard non-OA locations, mixed article versions and third-party hosts."""
        ok = {"is_oa": True, "pdf_url": PDF, "landing_page_url": "https://doi.org/" + DOI}
        work = dict(doi=DOI, title=TITLE, locations=[ok, dict(ok, is_oa=False),
                    dict(ok, pdf_url=PDF+"0"), dict(ok, pdf_url=PDF.replace("chemrxiv.org", "other.net")),
                    dict(ok, landing_page_url="https://doi.org/"+DOI+"0")])
        self.assertEqual(list(open_locations(work, PAPER)), [(DOI, PDF)])
        self.assertFalse(list(open_locations(dict(work, title="Not this paper"), PAPER)))

    def test_header(self):
        """Require both a full DOI token and the article title on the first page."""
        self.assertEqual(match_document(TITLE + "\n" + DOI, PAPER), DOI)
        for header in [TITLE, TITLE + "\n" + DOI + "0", DOI, "Other work\n" + DOI]:
            self.assertFalse(match_document(header, PAPER))
        for text in ["Figure 1", "Table of Contents", "See graphical abstract below"]:
            self.assertIsNone(LABEL.search(text))

    def test_denied(self):
        """Record a denial once and skip this host for the rest of the scan."""
        with TemporaryDirectory() as folder, patch("toc_pdf.time.sleep"), patch("toc_pdf.download") as read:
            from urllib.error import HTTPError
            read.side_effect = HTTPError(PDF, 403, "", {}, None)
            rows = run([(DOI, PDF), (DOI, PDF)], PAPER, Path(folder))
            self.assertEqual([r["status"] for r in rows], ["blocked", "skipped"])
            read.assert_called_once()
            self.assertEqual(json.loads((Path(folder) / "report.json").read_bytes()), rows)

    def test_layout(self):
        """Use a controlled raster fixture to verify geometry and Figure 1 rejection."""
        try:
            import pypdfium2
            from reportlab.pdfgen.canvas import Canvas
            from reportlab.lib.utils import ImageReader
            from PIL import Image
        except ImportError:
            self.skipTest("PDF layout test requires pypdfium2, Pillow and reportlab")
        with TemporaryDirectory() as folder:
            for label, expected in [("Graphical Abstract", "candidate"), ("Figure 1", "no_label"),
                                    ("TOC Graphic", "candidate")]:
                stream = io.BytesIO()
                page = Canvas(stream, pagesize=(595, 842))
                page.drawString(70, 780, TITLE)
                page.drawString(70, 760, DOI)
                page.drawString(70, 700, label)
                page.drawImage(ImageReader(Image.new("RGB", (320, 125), "blue")), 70, 555, 320, 125)
                page.showPage()
                page.save()
                row = inspect_pdf(stream.getvalue(), PAPER, Path(folder))
                self.assertEqual(row["status"], expected)
                if "preview" in row:
                    with Image.open(Path(folder) / row["preview"]) as preview:
                        self.assertEqual(preview.size, (640, 250))
