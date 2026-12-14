"""Backfill exact DOI matches from recent public copies of publisher RSS entries.

Feedly's unauthenticated stream returns at most 50 items, without pagination.
Query only journal URLs, never private reading data, and trust no mirror image
or thumbnail. All accepted assets still undergo the normal byte-level checks.
"""
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import unquote, urlencode, urlparse
from urllib.request import Request, urlopen

from publisher_toc import GraphicHTMLParser, NON_ARTICLE, UA, canonical_doi, is_acs_feed_graphic

STREAM_API = "https://cloud.feedly.com/v3/streams/contents?"
MAX_BYTES = 3_000_000
MAX_ITEMS = 50
# DOI journal prefix -> publisher feed code. Only audited entry formats.
ACS_CODES = {
    "jacs": "jacsat", "acs.orglett": "orlef7", "acs.joc": "joceah",
    "acscatal": "accacs", "jacsau": "jaaucr", "acscentsci": "acscii",
    "acs.organomet": "orgnd7", "acsmaterialsau": "amacgu",
    "polymscitech": "pstoco", "cbe": "cbehb5",
}
WILEY_CODES = {
    "aoc": ("10990739", "onlinelibrary.wiley.com", "toc"),
    "celc": ("21960216", "chemistry-europe.onlinelibrary.wiley.com", "blkfxd"),
    "ajoc": ("21935815", "aces.onlinelibrary.wiley.com", "gra"),
}


def history_feed(doi):
    """Return a fixed official feed for an eligible canonical DOI, or empty."""
    prefix, _, suffix = doi.partition("/")
    journal = suffix.rpartition(".")[0]
    if prefix == "10.1021" and journal in ACS_CODES:
        return f"https://pubs.acs.org/rss/{ACS_CODES[journal]}/asap.xml"
    if prefix == "10.1002" and journal in WILEY_CODES:
        return f"https://onlinelibrary.wiley.com/feed/{WILEY_CODES[journal][0]}/most-recent"
    return ""


def article_graphic(item, feed, wanted):
    """Return a (DOI, image) pair or None for an ambiguous or unrelated entry.

    Match originId and the publisher landing link independently. References
    in the article text and the mirror's own visual suggestions are ignored.
    """
    if item.get("origin", {}).get("streamId") != "feed/" + feed:
        return None
    links = item.get("alternate", [])
    if len(links) != 1 or NON_ARTICLE.search(item.get("title") or ""):
        return None
    link = links[0]["href"]
    page = urlparse(link)
    if page.scheme != "https":
        return None
    if page.netloc == "pubs.acs.org":
        parts = unquote(page.path).lower().split("/")
        if (len(parts) < 7 or parts[2:4] != ["article", "doi"]
                or item.get("originId") != link):
            return None
        doi = "/".join(parts[4:6])
        if doi not in wanted or history_feed(doi) != feed or feed != f"https://pubs.acs.org/rss/{parts[1]}/asap.xml":
            return None
        fragment = item.get("summary", {}).get("content", "")
        family = "acs"
    else:
        doi = item.get("originId", "").lower()
        if doi not in wanted or history_feed(doi) != feed or not doi.startswith("10.1002/"):
            return None
        tags = [tag.lower() for tag in item.get("keywords", [])]
        if len(tags) != 1 or tags[0] not in {"research article", "review"}:
            return None
        journal, number = doi.split("/")[1].split(".")
        _, host, slot = WILEY_CODES[journal]
        if (page.netloc != host or page.path.lower() != "/doi/" + doi or not number.isdigit()):
            return None
        fragment = item.get("content", {}).get("content", "")
        family = "wiley"

    if len(re.findall(r"<img\b", fragment, re.I)) != 1:
        return None
    parser = GraphicHTMLParser(feed, family)
    parser.feed(fragment)
    if len(parser.raw_images) != 1:
        return None
    image = parser.raw_images[0]
    asset = urlparse(image)
    if family == "acs":
        if (asset.netloc != "acs.silverchair-cdn.com" or not is_acs_feed_graphic(image, doi)
                or not asset.path.startswith(f"/acs/content_public/journal/{parts[1]}/")):
            return None
    else:
        path = rf"/cms/asset/[a-f0-9-]{{36}}/{journal}{number}-{slot}-0001-m\.png"
        if asset.netloc != host or not re.fullmatch(path, asset.path):
            return None
        if slot == "blkfxd" and not re.fullmatch(
                r"\s*<img\b[^>]+>\s*<p>.+?</p>\s*<br\s*/?>\s*<p>.+?</p>\s*", fragment, re.I | re.S):
            return None
    return doi, image


def stream_matches(items, feed, wanted):
    """Index distinct verified-source candidates, dropping malformed items and conflicts."""
    candidates = {}
    for item in items[:MAX_ITEMS]:
        try:
            pair = article_graphic(item, feed, wanted)
        except (TypeError, KeyError, ValueError, AttributeError, IndexError):
            continue
        if pair:
            doi, image = pair
            candidates.setdefault(doi, set()).add(image)
    return {doi: (next(iter(images)), feed) for doi, images in candidates.items() if len(images) == 1}


def history_index(papers, direct):
    """Resolve missing papers only, preserving direct hits and stopping on rate limits."""
    groups = {}
    for paper in papers:
        doi = canonical_doi(paper.get("doi"))
        if not paper.get("toc_url") and doi not in direct and (feed := history_feed(doi)):
            groups.setdefault(feed, set()).add(doi)
    results = {}
    for index, (feed, wanted) in enumerate(groups.items()):
        if index:
            time.sleep(1)
        query = urlencode({"streamId": "feed/" + feed, "count": MAX_ITEMS, "unreadOnly": "false"})
        try:
            req = Request(STREAM_API + query, headers={"User-Agent": UA, "Accept": "application/json"})
            with urlopen(req, timeout=8) as response:
                data = response.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("Oversized feed history")
            items = json.loads(data)["items"]
            if isinstance(items, list):
                results.update(stream_matches(items, feed, wanted))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print(f"RSS history unavailable for {feed}: {type(exc).__name__} {getattr(exc, 'code', '')}")
            if isinstance(exc, HTTPError) and exc.code in {401, 403, 429}:
                break
    print(f"Publisher RSS history: {len(results)} additional candidates across {len(groups)} eligible feeds")
    return results
