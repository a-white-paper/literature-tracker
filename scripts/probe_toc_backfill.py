"""Read-only probe of additional feed and historical sources against the archive."""
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from publisher_toc import load_feed_index, canonical_doi, image_access_status, verified_feed_links
from archive_toc import archive_graphics, prepare_archive_rows
from fetch_toc import backfill_batch, valid_candidate

from urllib.parse import urlencode
from urllib.request import Request, urlopen
from publisher_toc import FEEDS, UA


def check_public_streams(missing):
    """Count older items in public RSS mirrors without importing untrusted content."""
    for title in ("Chemical Communications", "Advanced Synthesis & Catalysis", "ChemRxiv",
                  "Organic Letters", "JACS", "ChemElectroChem", "Green Chemistry"):
        feed = FEEDS[title][1]
        query = urlencode({"streamId": "feed/" + feed, "count": 50, "unreadOnly": "false"})
        try:
            req = Request("https://cloud.feedly.com/v3/streams/contents?" + query,
                          headers={"User-Agent": UA, "Accept": "application/json"})
            with urlopen(req, timeout=8) as response:
                items = json.loads(response.read(3000000))["items"]
            rows = [json.dumps(item).lower() for item in items]
            hits = [p["doi"] for p in missing if any(p["doi"] in row for row in rows)]
            print(f"Public RSS history {title}: {len(rows)} items, "
                  f"{sum('<img' in row for row in rows)} with images, DOI mentions {hits}")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print(f"Public RSS history unavailable {title}: {type(exc).__name__} {getattr(exc, 'code', '')}")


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
