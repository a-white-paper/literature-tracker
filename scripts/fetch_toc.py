"""Add explicitly identified publisher graphical abstracts to accepted papers.

1. Fetch journal RSS/Atom feeds once and match their entries by exact DOI.
2. Reuse previously verified image links when a feed has no matching graphic.
3. Inspect publisher pages using explicit graphical-abstract markup and
   publisher-specific image filename rules.
4. Retry missing images on the next scheduled run without inventing images.

Only image links are stored. The final validator still rejects generic article
images, logos and other non-TOC graphics. No third-party packages are required.
"""

import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from publisher_toc import GraphicHTMLParser, canonical_doi, load_feed_index, publisher_family, image_is_accessible, retain_recent_feed_links
from validate_toc import is_verified_toc


ROOT = Path(__file__).resolve().parents[1]
PAPERS_FILE = ROOT / "papers.json"

MAX_WORKERS = 4
REQUEST_TIMEOUT = 15

USER_AGENT = (
    "Mozilla/5.0 (compatible; LiteratureTracker/1.0; "
    "+https://github.com/a-white-paper/literature-tracker)"
)

def normalize_title(title):
    """Create a stable title key for matching today's papers to prior data."""
    return re.sub(r"[^a-z0-9]+", "", str(title or "").lower())


def normalized_doi(paper):
    """Return a bare DOI string for a normalized paper record."""
    return str(paper.get("doi") or "").replace("https://doi.org/", "").strip()


def paper_cache_keys(paper):
    """Use exact DOI when available; do not mix different DOI versions."""
    doi = canonical_doi(paper.get("doi"))
    if doi:
        return [f"doi:{doi}"]
    title_key = normalize_title(paper.get("title"))
    return [f"title:{title_key}"] if title_key else []


def load_previous_image_cache():
    """Recover previously published and validated image links and provenance."""
    try:
        raw = subprocess.check_output(
            ["git", "show", "HEAD:papers.json"],
            cwd=ROOT, text=True, stderr=subprocess.DEVNULL,
        )
        previous = json.loads(raw)
    except Exception:
        return {}

    cache = {}
    for paper in previous.get("papers") or []:
        if not is_verified_toc(paper):
            continue
        value = (paper["toc_url"], paper["toc_kind"], paper.get("toc_source") or "previous archive")
        for key in paper_cache_keys(paper):
            cache[key] = value
    return cache


def add_unique_url(urls, value):
    """Append a usable URL to a list once, preserving preference order."""
    if not value:
        return
    value = str(value).strip()
    if value.startswith("http") and value not in urls:
        urls.append(value)


def publisher_url_candidates(doi):
    """Construct predictable publisher URLs for common chemistry DOI prefixes.

    These URLs avoid doi.org entirely and are intentionally placed before
    metadata-resolver results because their host/path patterns are stable and
    easy to audit.
    """
    urls = []
    doi_lower = doi.lower()
    suffix = doi.split("/", 1)[1] if "/" in doi else ""

    if doi_lower.startswith("10.1038/") and suffix:
        add_unique_url(urls, f"https://www.nature.com/articles/{suffix}")

    if doi_lower.startswith("10.1021/"):
        add_unique_url(urls, f"https://pubs.acs.org/doi/{doi}")

    if doi_lower.startswith("10.1002/"):
        add_unique_url(urls, f"https://onlinelibrary.wiley.com/doi/{doi}")

    return urls


def datacite_article_page(doi):
    """Resolve the registered landing URL for DataCite-managed DOIs.

    ChemRxiv's 10.26434 DOI family is registered with DataCite, whose metadata
    contains the canonical preprint landing page even when DOI redirects are
    blocked to a GitHub-hosted runner.
    """
    if not doi.lower().startswith("10.26434/"):
        return ""

    api_url = f"https://api.datacite.org/dois/{quote(doi, safe='')}"
    request = Request(
        api_url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.api+json"},
    )

    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            payload = json.load(response)
        return (((payload.get("data") or {}).get("attributes") or {}).get("url") or "")
    except Exception as exc:
        print(f"DataCite lookup failed for {doi}: {exc}")
        return ""


def crossref_article_pages(doi):
    """Resolve publisher URLs exposed by Crossref metadata."""
    if not doi:
        return []

    api_url = f"https://api.crossref.org/works/{quote(doi, safe='')}"
    request = Request(
        api_url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )

    urls = []
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            message = (json.load(response).get("message") or {})

        resource = message.get("resource") or {}
        primary = resource.get("primary") or {}
        add_unique_url(urls, primary.get("URL"))

        # Crossref sometimes exposes full-text links even when the main URL is
        # only a DOI resolver. HTML links are especially useful for TOC parsing.
        for item in message.get("link") or []:
            if not isinstance(item, dict):
                continue
            content_type = str(item.get("content-type") or "").lower()
            intended_for = str(item.get("intended-application") or "").lower()
            if "html" in content_type or intended_for in {"text-mining", "similarity-checking"}:
                add_unique_url(urls, item.get("URL"))

        main_url = message.get("URL") or ""
        if "doi.org/" not in main_url:
            add_unique_url(urls, main_url)
    except Exception as exc:
        print(f"Crossref lookup failed for {doi}: {exc}")

    return urls


def openalex_article_pages(doi):
    """Resolve direct publisher/repository landing pages through OpenAlex."""
    urls = []
    if not doi:
        return urls

    identifier = quote(f"https://doi.org/{doi}", safe=":/")
    api_url = f"https://api.openalex.org/works/{identifier}"
    request = Request(
        api_url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )

    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            work = json.load(response)

        primary = work.get("primary_location") or {}
        best_oa = work.get("best_oa_location") or {}
        add_unique_url(urls, primary.get("landing_page_url"))
        add_unique_url(urls, best_oa.get("landing_page_url"))

        for location in work.get("locations") or []:
            add_unique_url(urls, (location or {}).get("landing_page_url"))
    except Exception as exc:
        print(f"OpenAlex landing-page lookup failed for {doi}: {exc}")

    return urls


def article_pages(paper):
    """Build an ordered set of publisher/article pages for one paper."""
    urls = []
    doi = normalized_doi(paper)

    if doi:
        for value in publisher_url_candidates(doi):
            add_unique_url(urls, value)

        add_unique_url(urls, datacite_article_page(doi))

        for value in crossref_article_pages(doi):
            add_unique_url(urls, value)

        for value in openalex_article_pages(doi):
            # Keep doi.org links out of the preferred set; they are known to be
            # blocked in this workflow environment and add no new information.
            if "doi.org/" not in value:
                add_unique_url(urls, value)

    stored_url = str(paper.get("url") or "")
    if stored_url and "doi.org/" not in stored_url:
        add_unique_url(urls, stored_url)

    # DOI resolver is retained only as a final direct-extraction attempt. It is
    # deliberately never used as the metadata-proxy target when a resolved page
    # is available.
    if doi:
        add_unique_url(urls, f"https://doi.org/{doi}")

    return urls


def page_image_candidates(page_url, family):
    """Read explicit graphical abstracts from the resolved article page."""
    request = Request(page_url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml",
    })
    with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
        final_url = response.geturl()
        if "html" not in response.headers.get("Content-Type", "").lower():
            return []
        html = response.read(3_500_000).decode("utf-8", errors="replace")

    parser = GraphicHTMLParser(final_url, family)
    parser.feed(html)
    return list(dict.fromkeys(parser.images))


def valid_candidate(url):
    """Apply the same conservative URL and type policy as final validation."""
    return is_verified_toc({"toc_url": url, "toc_kind": "graphical abstract"})


def extract_toc_for_paper(paper, cache, feed_index):
    """Return (image URL, kind, source); retry unresolved papers on future runs."""
    doi = canonical_doi(paper.get("doi"))
    match = feed_index.get(doi)
    if match and valid_candidate(match[0]) and image_is_accessible(match[0]):
        return match[0], "graphical abstract", match[1]

    # Preserve verified historical results if a paper has left the recent feed.
    for key in paper_cache_keys(paper):
        if key in cache:
            return cache[key]

    # A generic social-preview image is never a TOC; skip metadata proxies
    # that cannot establish this distinction. No access-control bypass is used.
    family = publisher_family(doi)
    errors = []
    for page_url in article_pages(paper):
        try:
            candidates = [url for url in page_image_candidates(page_url, family) if valid_candidate(url)]
        except Exception as exc:
            errors.append(f"{urlparse(page_url).netloc}: {exc}")
            continue
        # Multiple distinct candidates are ambiguous; prefer leaving the card
        # empty instead of choosing an arbitrary article figure.
        if len(candidates) == 1 and image_is_accessible(candidates[0]):
            return candidates[0], "graphical abstract", page_url

    if errors:
        print(f"TOC unavailable: {paper.get('title', 'Untitled')} — " + " | ".join(errors[:4]))
    return "", "", ""


def enrich_one(index, paper, cache, feed_index):
    """Return the enriched record without changing any bibliographic fields."""
    toc_url, toc_kind, toc_source = extract_toc_for_paper(paper, cache, feed_index)
    enriched = dict(paper)
    enriched.update(toc_url=toc_url, toc_kind=toc_kind, toc_source=toc_source)
    return index, enriched


def main():
    """Load papers.json, enrich its records concurrently, and save it back."""
    payload = json.loads(PAPERS_FILE.read_text(encoding="utf-8"))
    papers = payload.get("papers") or []
    cache = load_previous_image_cache()
    feed_index = retain_recent_feed_links(load_feed_index(), ROOT / 'toc_feed_cache.json')

    enriched = [None] * len(papers)
    found_count = 0
    graphical_abstract_count = 0

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [
            executor.submit(enrich_one, index, paper, cache, feed_index)
            for index, paper in enumerate(papers)
        ]

        for future in as_completed(futures):
            index, paper = future.result()
            enriched[index] = paper
            if paper.get("toc_url"):
                found_count += 1
                if paper.get("toc_kind") == "graphical abstract":
                    graphical_abstract_count += 1
                print(
                    f"TOC found ({paper.get('toc_source')}): "
                    f"{paper.get('title', 'Untitled')}"
                )

    payload["papers"] = enriched
    PAPERS_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(
        f"TOC enrichment complete: {found_count}/{len(papers)} papers have a "
        f"visual ({graphical_abstract_count} identified graphical abstracts); "
        f"publisher feed DOI matches available: {len(feed_index)}."
    )


if __name__ == "__main__":
    main()
