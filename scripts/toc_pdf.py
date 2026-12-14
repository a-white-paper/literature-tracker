"""Review explicit graphical abstracts in local or openly offered PDF documents.

Only derived previews and diagnostics go into .probe. Never add a PDF, an
unreviewed crop, or an inferred URL to the public dataset. The viewer needs
pypdfium2 and Pillow only when the user explicitly chooses the PDF tool.
"""
import argparse
import hashlib
import json
import re
import time
from html import escape
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from feed_history import title_key
from publisher_toc import UA, canonical_doi

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / ".probe" / "pdf-review"
MAX_BYTES = 24_000_000
MAX_PAGES = 60
MAX_SIDE = 1800
BATCH = 35
# DOI matching preserves versions and rejects prefixes of longer identifiers.
IDENTIFIER = re.compile(r"(?<![a-z0-9])10\.\d{4,9}/[a-z0-9._;()/-]+", re.I)
LABEL = re.compile(
    r"^[ \t]*(?:graphical abstract|abstract graphic|toc (?:graphic|image|entry|artwork)|"
    r"(?:for )?table of contents (?:graphic|image|only))[ \t]*[:.]?[ \t]*\r?$", re.I | re.M)
# Restrict OA requests to audited publisher and institutional hosts. A location
# may describe a related preprint. Check its DOI before requesting the PDF.
PDF_HOSTS = {
    "chemrxiv.org", "pubs.acs.org", "pubs.rsc.org", "onlinelibrary.wiley.com",
    "www.chinesechemsoc.org", "www.frontiersin.org", "www.mdpi.com", "www.nature.com",
    "www.researchsquare.com", "www.biorxiv.org", "www.tandfonline.com", "www.science.org",
    "oss.sciexplor.com", "strathprints.strath.ac.uk", "publikationen.bibliothek.kit.edu",
    "epub.uni-regensburg.de", "ora.ox.ac.uk", "ousar.lib.okayama-u.ac.jp", "infoscience.epfl.ch",
}


class NoRedirect(HTTPRedirectHandler):
    """Keep responses on audited hosts and out of login or consent flows."""

    def redirect_request(self, *args, **kwargs):
        """Decline all automatic redirects, leaving the caller an HTTP error."""
        return None


def download(url, mime, limit):
    """Return bounded bytes of the declared type, propagating access failures."""
    request = Request(url, headers={"User-Agent": UA, "Accept": mime})
    with build_opener(NoRedirect()).open(request, timeout=12) as response:
        if response.status != 200 or response.headers.get_content_type() != mime:
            raise ValueError("unexpected_content")
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("oversize")
    return data


def open_locations(work, wanted):
    """Yield declared OA URLs for this exact OpenAlex DOI and title only."""
    doi = canonical_doi(work.get("doi"))
    if doi not in wanted or not title_key(work.get("title")):
        return
    if title_key(wanted[doi]["title"]) != title_key(work["title"]):
        return
    for loc in work.get("locations") or []:
        link = loc.get("pdf_url") or ""
        parsed = urlparse(link)
        if (loc.get("is_oa") is not True or parsed.scheme != "https" or parsed.netloc not in PDF_HOSTS
                or parsed.fragment or parsed.query or not parsed.path.startswith("/")):
            continue
        landing = loc.get("landing_page_url") or ""
        if urlparse(landing).hostname in {"doi.org", "dx.doi.org"} and canonical_doi(landing) != doi:
            continue
        if parsed.netloc in {"chemrxiv.org", "onlinelibrary.wiley.com", "pubs.acs.org", "pubs.rsc.org"}:
            if not re.search(re.escape(doi) + r"(?:/|$)", parsed.path.lower()):
                continue
        if parsed.netloc == "chemrxiv.org" and parsed.path.lower() != "/doi/pdf/" + doi:
            continue
        yield doi, link


def discover(wanted):
    """Batch public DOIs only. Return deduplicated PDF candidates, never send local files."""
    ids = list(wanted)
    result = {}
    for start in range(0, len(ids), BATCH):
        batch = ids[start:start+BATCH]
        params = urlencode({"filter": "doi:" + "|".join(batch), "per_page": 50,
                            "select": "doi,title,locations"})
        data = download("https://api.openalex.org/works?" + params, "application/json", 3_000_000)
        for work in json.loads(data)["results"]:
            for doi, url in open_locations(work, wanted):
                if doi in batch:
                    result.setdefault((doi, url), None)
        time.sleep(0.5)
    return list(result)


def match_document(header, wanted):
    """Require a unique library DOI on page one plus the normalized article title."""
    found = {m.group().lower().rstrip(".,;)") for m in IDENTIFIER.finditer(header)}
    matches = found & wanted.keys()
    if len(matches) != 1:
        return ""
    doi = matches.pop()
    title = title_key(wanted[doi]["title"])
    return doi if title and title in title_key(header) else ""


def region(page, text, match):
    """Return the bounds of one isolated image immediately below a standalone label.

    PDFium coordinates start at bottom left. Reject ordinary illustrations,
    multi-panel ambiguity, page rotation, text in the crop and unusual geometry.
    Vector-only graphics are left for page-level manual review.
    """
    import pypdfium2.raw as raw
    width, height = page.get_size()
    if page.get_rotation() or not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE):
        return
    # A descender in e.g. "Graphic" extends below the initial capital.
    # Use the whole label, or the tail can be mistaken for a caption.
    glyphs = [text.get_charbox(i) for i in range(match.start(), match.end())
              if not match[0][i - match.start()].isspace()]
    x = min(g[0] for g in glyphs)
    bottom = min(g[1] for g in glyphs)
    boxes = []
    for obj in page.get_objects(filter=[raw.FPDF_PAGEOBJ_IMAGE]):
        left, low, right, top = obj.get_bounds()
        if (0 <= left < right <= width and 0 <= low < top <= height
                and 0 <= bottom - top <= 48 and left-24 <= x <= right+24
                and right - left >= 80 and top - low >= 30):
            boxes.append((left, low, right, top))
    if len(boxes) != 1:
        return
    left, low, right, top = boxes[0]
    if text.get_text_bounded(left, low, right, max(top, bottom - 1)).strip():
        return
    below = text.get_text_bounded(left, max(0, low-30), right, low).strip()
    if not re.match(r"(?:fig(?:ure)?\.?|scheme|table)\s*\d", below, re.I):
        return left, low, width - right, height - top


def inspect_pdf(data, wanted, output):
    """Match PDF bytes against papers. Return a local review record, never a public URL."""
    import pypdfium2 as pdf
    if not data.startswith(b"%PDF-") or len(data) > MAX_BYTES:
        return {"status": "invalid_pdf"}
    digest = hashlib.sha256(data).hexdigest()
    doc = pdf.PdfDocument(data)
    try:
        if not 0 < len(doc) <= MAX_PAGES:
            return {"status": "page_limit"}
        first = doc[0].get_textpage().get_text_bounded()
        doi = match_document(first, wanted)
        if not doi:
            return {"status": "identity_mismatch"}
        row = {"doi": doi, "sha256": digest, "status": "no_label"}
        marked = []
        for number in range(len(doc)):
            page = doc[number]
            text = page.get_textpage()
            # Work in PDFium character indices. Only trust bounds when the
            # Unicode string and native character offsets agree exactly.
            content = text.get_text_range()
            for marker in LABEL.finditer(content):
                crop = region(page, text, marker) if len(content) == text.count_chars() else None
                marked.append((number, crop))
        if not marked:
            return row
        row.update(status="manual_review", pages=[n+1 for n, _ in marked])
        if len(marked) != 1 or marked[0][1] is None:
            return row
        number, crop = marked[0]
        name = digest + ".png"
        output.mkdir(parents=True, exist_ok=True)
        bitmap = doc[number].render(scale=2, crop=crop)
        bitmap.to_pil().save(output / name)
        return dict(row, preview=name, status="candidate")
    finally:
        doc.close()


MESSAGES = {
    "candidate": "已提取候选，需人工核对", "manual_review": "有明确标记，请打开原文核对版面",
    "identity_mismatch": "首页 DOI 或标题不符", "no_label": "未找到明确图文摘要标记",
    "page_limit": "页数超出检查范围", "invalid_pdf": "文件格式或大小不符合要求",
    "blocked": "站点拒绝访问，已停止访问该主机", "read_failed": "未能读取文件",
    "skipped": "该主机已暂停，本次跳过",
}


def write_report(output, rows):
    """Save the local progress and an offline report without embedding remote content."""
    output.mkdir(parents=True, exist_ok=True)
    temp = output / "report.tmp"
    temp.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(output / "report.json")
    content = ['<!doctype html><html lang="zh-CN"><meta charset=utf-8>',
               '<meta name="viewport" content="width=device-width,initial-scale=1">',
               '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
               'img-src \'self\' file:; style-src \'unsafe-inline\'">',
               '<title>PDF 图文摘要核对</title><style>body{font:16px/1.65 system-ui;color:#193858;'
               'max-width:900px;margin:30px auto;padding:0 16px;background:#f5f7fb}'
               'article{padding:18px;background:white;border-radius:14px;margin:12px 0;'
               'overflow-wrap:anywhere}img{display:block;max-width:100%;margin-top:16px}'
               'a{color:#195a81}strong{color:#076853}</style><h1>PDF 图文摘要核对</h1>',
               f'<p>共 {len(rows)} 条记录，已生成 {sum("preview" in r for r in rows)} 张本地候选图。'
               '仅供核对，不会自动上传或修改文献库。</p>']
    for r in sorted(rows, key=lambda row: ("preview" not in row, "pages" not in row)):
        page = str(r.get("pages", [""])[0])
        href = r["source"] + ("#page=" + page if page else "")
        msg = MESSAGES[r["status"]]
        doc = escape(r.get("doi") or r["name"])
        content.append(f'<article><strong>{msg}</strong> · {doc}<br>'
                       f'<a href="{escape(href, quote=True)}" rel="noreferrer" target="_blank">'
                       + (f"查看原文第 {page} 页" if page else "查看原文") + "</a>")
        if "preview" in r:
            content.append(f'<img alt="待核对的图文摘要" src="{escape(r["preview"], quote=True)}">')
        content.append("</article>")
    (output / "index.html").write_text("\n".join(content) + "</html>", encoding="utf-8")


def run(tasks, wanted, output, resume=False):
    """Inspect (expected DOI, path or HTTPS URL) pairs. Keep successful results on interruption."""
    prior = {}
    if resume and (output / "report.json").is_file():
        for row in json.loads((output / "report.json").read_bytes()):
            if (row["status"] in {"candidate", "manual_review", "no_label"}
                    and re.fullmatch(r"[a-f0-9]{64}", row.get("sha256", ""))
                    and ("preview" not in row or row["preview"] == row["sha256"] + ".png")):
                prior[(row.get("doi"), row["source"])] = row
    rows, blocked = [], set()
    for position, (doi, source) in enumerate(tasks, 1):
        remote = isinstance(source, str)
        url = source if remote else source.resolve().as_uri()
        host = urlparse(url).netloc
        cached = prior.get((doi, url)) if remote else None
        if cached and ("preview" not in cached or (output / cached["preview"]).is_file()):
            result = cached
        elif remote and host in blocked:
            result = {"status": "skipped"}
        else:
            try:
                if remote:
                    time.sleep(0.8)
                    data = download(source, "application/pdf", MAX_BYTES)
                else:
                    with source.open("rb") as handle:
                        data = handle.read(MAX_BYTES + 1)
                result = inspect_pdf(data, {doi: wanted[doi]} if doi else wanted, output)
            except HTTPError as exc:
                if exc.code in {401, 403, 429, 451}:
                    blocked.add(host)
                result = {"status": "blocked" if host in blocked else "read_failed", "http": exc.code}
            except (ValueError, OSError, RuntimeError, OverflowError) as exc:
                result = {"status": "read_failed", "error": type(exc).__name__}
        result.update(source=url, name=host if remote else source.name)
        if doi:
            result.setdefault("doi", doi)
        rows.append(result)
        print(f"[{position}/{len(tasks)}] {result.get('doi', result['name'])}  {result['status']}", flush=True)
        write_report(output, rows)
    if not rows:
        write_report(output, [])
    print(f"本地报告 {output / 'index.html'}")
    return rows


def main():
    """Review explicitly selected local PDFs or a bounded batch of public OA records."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--open-access", action="store_true", help="检查缺图文献的开放 PDF")
    parser.add_argument("--limit", type=int, help="最多检查的链接数")
    parser.add_argument("--resume", action="store_true", help="复用上次已核对的开放 PDF 记录")
    parser.add_argument("--show", action="store_true", help="在浏览器打开本地报告")
    args = parser.parse_args()
    if bool(args.files) == args.open_access or (args.limit is not None and args.limit < 1):
        parser.error("请选择本地 PDF 或 --open-access 参数，检查数量须为正数")
    try:
        import pypdfium2
        from PIL import Image
    except ImportError:
        parser.error("请安装本地 PDF 依赖，请参阅 README.md")
    papers = json.loads((ROOT / "papers.json").read_bytes())["papers"]
    wanted = {canonical_doi(p["doi"]): p for p in papers if p.get("doi")
              and (not args.open_access or not p.get("toc_url"))}
    if args.open_access:
        tasks = discover(wanted)
        output = OUTPUT / "open"
    else:
        if any(p.suffix.lower() != ".pdf" or not p.is_file() for p in args.files):
            parser.error("仅接受现有 PDF 文件")
        tasks = [(None, p) for p in args.files]
        output = OUTPUT / "local"
    run(tasks[:args.limit], wanted, output, args.resume)
    if args.show:
        import webbrowser
        webbrowser.open((output / "index.html").as_uri())


if __name__ == "__main__":
    main()
