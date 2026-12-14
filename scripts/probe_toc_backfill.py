"""Read-only probe of additional feed and historical sources against the archive."""
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from publisher_toc import load_feed_index, canonical_doi, image_access_status, verified_feed_links
from archive_toc import archive_graphics, prepare_archive_rows
from fetch_toc import backfill_batch, valid_candidate

from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
from publisher_toc import FEEDS, ISSUE_FEEDS, UA, GraphicHTMLParser, PUBLISHER_DOMAINS
import re
import time


def check_public_streams(missing):
    """Inspect publisher metadata and DOI-linked article assets in public streams."""
    sources = {code: ("acs", f"https://pubs.acs.org/rss/{code}/asap.xml")
               for code in ("jpclcd", "pstoco", "cbehb5", "aacabd", "mamobx", "amacgu")}
    sources.update({key: FEEDS[key] for key in ("Asian Journal of Organic Chemistry",
                    "ChemElectroChem", "Chinese Journal of Chemistry", "ChemSusChem")})
    sources.update({key: ("wiley", f"https://onlinelibrary.wiley.com/feed/{key}/most-recent")
                    for key in ("10990739", "26289725", "16146840", "23669608")})
    for title, (family, feed) in sources.items():
        query = urlencode({"streamId": "feed/" + feed, "count": 50, "unreadOnly": "false"})
        time.sleep(1)
        try:
            req = Request("https://cloud.feedly.com/v3/streams/contents?" + query,
                          headers={"User-Agent": UA, "Accept": "application/json"})
            with urlopen(req, timeout=10) as response:
                items = json.loads(response.read(3000000))["items"]
            for item in items:
                raw = json.dumps(item).lower()
                hits = [p["doi"] for p in missing if p['doi'] in raw]
                if not hits:
                    continue
                data = dict(origin=item.get("origin",{}).get("streamId"), identifier=item.get("originId"),
                            links=item.get("alternate"), category=item.get("categories"), tags=item.get("keywords", [])[:3], hit=hits)
                for key in ["summary", "content"]:
                    fragment = item.get(key, {}).get("content", "")
                    parser = GraphicHTMLParser(feed, family)
                    parser.feed(fragment)
                    imgs = [u for u in parser.raw_images if urlparse(u).hostname in
                            {"acs.silverchair-cdn.com", "rscj.silverchair-cdn.com", "pubs.rsc.org",
                             "aces.onlinelibrary.wiley.com", "onlinelibrary.wiley.com", "advanced.onlinelibrary.wiley.com",
                             "chemistry-europe.onlinelibrary.wiley.com"}]
                    data[key] = [imgs[:2], re.findall(r"</?\w+", fragment)[:18]]
                print("TOC history " + json.dumps(data))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print(f"Public RSS history unavailable {title}: {type(exc).__name__} {getattr(exc, 'code', '')}")
            if getattr(exc, "code", 0) == 429:
                break


def probe_archive(paper, rows, errors):
    """Test one historical lookup without changing published data."""
    doi = canonical_doi(paper.get("doi"))
    try:
        if doi in errors:
            return doi, errors[doi]
        if not rows.get(doi):
            return doi, "no_archive_match"
        candidates = archive_graphics(doi, rows.get(doi, []))
        if not candidates:
            return doi, "no_explicit_graphic"
        return doi, ("verified" if any(valid_candidate(url) and image_access_status(url) == "verified"
                                    for url, _ in candidates) else "image_unreachable")
    except Exception as exc:
        return doi, type(exc).__name__

def main():
    """Measure incremental verified coverage for papers already in the archive."""
    papers = json.loads((Path(__file__).resolve().parents[1] / "papers.json").read_text(encoding="utf-8"))["papers"]
    index = load_feed_index()
    proofs = verified_feed_links(Path(__file__).resolve().parents[1] / "toc_feed_cache.json")
    print(f"Independently verified feed cache: {len(proofs)} DOI links")
    missing = [p for p in papers if not p.get("toc_url")]
    check_public_streams(missing)
    matches = [p for p in missing if canonical_doi(p.get("doi")) in index]
    with ThreadPoolExecutor(max_workers=4) as pool:
        retained = [p for p in papers if p.get("toc_url")]
        previous = list(pool.map(image_access_status, [p["toc_url"] for p in retained]))
        print("Published image diagnostics: " + json.dumps(Counter(previous), sort_keys=True))
        statuses = list(pool.map(image_access_status, [index[canonical_doi(p["doi"])][0] for p in matches]))
        verified = [status == "verified" for status in statuses]
        print("Image response diagnostics: " + json.dumps(Counter(statuses), sort_keys=True))
        for p, status in zip(matches, statuses):
            print(f"Image response: {p['doi']} ({p['journal']}): {status}")
        print(f"Incremental feed backfill: {len(matches)} matched missing records; {sum(verified)} accessible graphics")
        for p, ok in zip(matches, verified):
            if ok:
                print(f"New verified historical/feed graphic: {p['doi']} ({p['journal']})")
        batch = [papers[i] for i in sorted(backfill_batch(papers, 20))]
        rows, errors = prepare_archive_rows([canonical_doi(p.get('doi')) for p in batch])
        print(f"Archive batch search: {len(rows)} resolved, {len(errors)} failed")
        results = list(pool.map(lambda paper: probe_archive(paper, rows, errors), batch))
    print("Open-access archive probe: " + json.dumps(Counter(status for _, status in results), sort_keys=True))
    for doi, status in results:
        if status == "verified":
            print(f"New verified OA archive graphic: {doi}")

if __name__ == "__main__":
    main()
