"""Discover recent relevant papers directly from official publisher RSS/Atom feeds.

The same admission and relevance rules as OpenAlex are used. Exact DOI and
normalized-title deduplication preserve the existing archive. Publication dates
and authors must come from the feed, not guesses. A feed description is labelled
as a publisher summary, not silently represented as a full abstract.
"""
import html
from collections import Counter
import json
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.request import Request, urlopen

from fetch_papers import OUTPUT, evaluate_admission, score_admitted_work, MIN_RELEVANCE_SCORE, normalize_title
from publisher_toc import FEEDS, UA, canonical_doi, entry_doi, local_name, publisher_family, parse_feed, retain_recent_feed_links

JOURNAL_NAMES = {"JACS": "Journal of the American Chemical Society", "JOC": "The Journal of Organic Chemistry"}
SKIP_TITLE = re.compile(r"^(?:correction|corrigendum|erratum|retraction|editorial|front cover|back cover|inside cover|cover picture|table of contents)\s*(?:[:.]|$)", re.I)


class TextExtractor(HTMLParser):
    """Extract visible text, without HTML, scripts, or style declarations."""
    def __init__(self):
        """Initialize the parser and its per-document state."""
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        """Process an opening HTML tag and its attributes, updating parser state."""
        if tag in {"script", "style"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        """Close the given HTML tag and discard its local context."""
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)

    def handle_data(self, data):
        """Collect relevant text from the current HTML context."""
        if not self.hidden:
            self.parts.append(data)


def plain(value):
    """Normalize publisher text for search without losing chemical punctuation."""
    parser = TextExtractor()
    parser.feed(html.unescape(value or ""))
    return " ".join(" ".join(parser.parts).split())


def fields(entry, names):
    """Return nonempty direct child field values in source order."""
    return [plain("".join(node.itertext())) for node in entry
            if local_name(node.tag) in names and plain("".join(node.itertext()))]


def publication_date(entry):
    """Use an explicit published/feed date, never the time of retrieval."""
    for name in ("publicationdate", "published", "pubdate", "date"):
        for value in fields(entry, {name}):
            try:
                return date.fromisoformat(value[:10])
            except ValueError:
                try:
                    return parsedate_to_datetime(value).date()
                except (ValueError, TypeError, OverflowError):
                    continue
    return None


def parse_candidates(raw, family, journal, source, today):
    """Parse recent articles, retaining source text and exact feed DOI."""
    # Use the same bounded XML safety rules as the graphical abstract parser.
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", raw, re.I):
        raise ValueError("Prohibited XML declaration")
    root = ET.fromstring(raw)
    if local_name(root.tag) not in {"rss", "rdf", "feed"}:
        raise ValueError("Not a journal feed")
    result = []
    for entry in root.iter():
        if local_name(entry.tag) not in {"item", "entry"}:
            continue
        doi = entry_doi(entry)
        if not doi or publisher_family(doi) != family:
            continue
        titles = fields(entry, {"title"})
        title = titles[0] if titles else ""
        published = publication_date(entry)
        if not title or SKIP_TITLE.search(title) or not published:
            continue
        if not today - timedelta(days=30) <= published <= today:
            continue
        summaries = fields(entry, {"description", "summary", "encoded", "abstract", "content"})
        summary = max(summaries, key=len, default="")
        authors = list(dict.fromkeys(fields(entry, {"creator", "author"})))
        result.append({
            "title": title, "doi": doi, "journal": JOURNAL_NAMES.get(journal, journal),
            "date": published.isoformat(), "authors": authors[:8],
            "url": "https://doi.org/" + doi,
            "abstract": summary, "abstract_source": "publisher feed summary",
            "discovery_source": source, "publication_date_source": "publisher feed date",
        })
    return result


def fetch_one(item):
    """Read one official feed; collect article metadata and graphic links together."""
    journal, (family, url) = item
    try:
        request = Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml"})
        with urlopen(request, timeout=20) as response:
            raw = response.read(4_000_001)
            if len(raw) > 4_000_000:
                raise ValueError("Oversized feed")
            final_url = response.geturl()
        images = parse_feed(raw, final_url, family)
        # The RSC HTTP feed is restricted to known publisher-owned image hosts
        # by the existing TOC loader; do not persist untrusted image hosts here.
        if url.startswith("http:"):
            from urllib.parse import urlparse
            from publisher_toc import PUBLISHER_DOMAINS
            domains = PUBLISHER_DOMAINS.get(family, ())
            images = {doi: image for doi, image in images.items()
                      if any((urlparse(image).hostname or "") == d or
                             (urlparse(image).hostname or "").endswith("." + d)
                             for d in domains)}
        rows = parse_candidates(raw, family, journal, url, datetime.now(timezone.utc).date())
        print(f"Discovery feed {journal}: {len(rows)} recent article records; {len(images)} image links")
        return rows, {doi: (image, url) for doi, image in images.items()}
    except Exception as exc:
        print(f"Discovery feed unavailable {journal}: {exc}")
        return [], {}


def apply_admission(paper):
    """Apply the existing OpenAlex topic and synthetic-organic filter unchanged."""
    index = {}
    for position, token in enumerate(paper.get("abstract", "").split()):
        index.setdefault(token, []).append(position)
    work = {"title": paper["title"], "abstract_inverted_index": index,
            "primary_location": {"source": {"display_name": paper["journal"]}}}
    accepted, _, metadata = evaluate_admission(work)
    if not accepted:
        return None
    relevance = score_admitted_work(work, metadata)
    if relevance < MIN_RELEVANCE_SCORE:
        return None
    return dict(paper, tags=metadata["tags"], relevance=relevance)


def merge_candidates(papers, candidates):
    """Append only relevant new DOI/title records; never overwrite archived metadata."""
    result = list(papers)
    doi_keys = {canonical_doi(p.get("doi")) for p in papers}
    titles = {normalize_title(p.get("title")) for p in papers}
    added = []
    for row in candidates:
        doi = canonical_doi(row.get("doi"))
        title_key = normalize_title(row.get("title"))
        if not doi or not title_key or doi in doi_keys or title_key in titles:
            continue
        admitted = apply_admission(row)
        if admitted is None:
            continue
        # Record the first time this paper enters the archive, not its publication date.
        admitted.setdefault("added_at", datetime.now(timezone.utc).date().isoformat())
        result.append(admitted)
        added.append(admitted)
        doi_keys.add(doi)
        titles.add(title_key)
    result.sort(key=lambda p: (p.get("date") or "", p.get("relevance") or 0), reverse=True)
    return result, added


def main(preview=False, cache_verified=False):
    """Preview without writes, save verified links only, or run normal discovery.

    The cache-only mode checks new candidates without changing papers.json.
    File and validation errors propagate to prevent publishing partial results.
    """
    payload = json.loads(OUTPUT.read_text(encoding="utf-8"))
    candidates, images = [], {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for rows, links in pool.map(fetch_one, FEEDS.items()):
            candidates.extend(rows)
            images.update(links)
    papers, added = merge_candidates(payload["papers"], candidates)
    from publisher_toc import image_access_status, verified_feed_links
    matched = [p for p in added if canonical_doi(p["doi"]) in images]
    accessible = []
    if preview or cache_verified:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(image_access_status, [images[canonical_doi(p["doi"])][0] for p in matched]))
            accessible = [p for p, status in zip(matched, results) if status == "verified"]
            print("New paper image diagnostics: " + json.dumps(Counter(results), sort_keys=True))
            proofs = verified_feed_links(OUTPUT.parent / "toc_feed_cache.json")
            retained = sum(proofs.get("doi:" + doi, (None,))[0] == images[doi][0]
                           for doi in (canonical_doi(p["doi"]) for p in matched))
            print(f"Independently verified new candidate URLs: {retained}/{len(matched)}")
            for paper, status in zip(matched, results):
                if status != "verified":
                    print(f"New paper image: {paper['doi']} {status}")
        for p in accessible:
            print(f"Verified new relevant article graphic: {p['doi']} — {p['title']}")
    print(f"Publisher discovery: {len(candidates)} candidates; {len(added)} new relevant papers; {len(matched)} have image links")
    if preview or cache_verified:
        print(f"New relevant papers with accessible images: {len(accessible)}/{len(matched)}")
        if cache_verified:
            checked = {canonical_doi(p["doi"]): images[canonical_doi(p["doi"])] for p in accessible}
            retain_recent_feed_links({}, OUTPUT.parent / "toc_feed_cache.json", verified=checked)
        return
    payload["papers"] = papers
    OUTPUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    retain_recent_feed_links(images, OUTPUT.parent / "toc_feed_cache.json")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--preview", action="store_true")
    mode.add_argument("--cache-verified", action="store_true")
    main(**vars(parser.parse_args()))
