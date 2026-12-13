"""Read-only probe of additional feed and historical sources against the archive."""
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from publisher_toc import load_feed_index, canonical_doi, image_is_accessible
from archive_toc import archive_graphics
from fetch_toc import backfill_batch, valid_candidate

def probe_archive(paper):
    """Test one historical lookup without changing published data."""
    doi = canonical_doi(paper.get("doi"))
    try:
        candidates = archive_graphics(doi)
        if not candidates:
            return doi, "no_explicit_graphic"
        return doi, ("verified" if any(valid_candidate(url) and image_is_accessible(url)
                                    for url, _ in candidates) else "image_unreachable")
    except Exception as exc:
        return doi, type(exc).__name__

def main():
    """Measure incremental verified coverage for papers already in the archive."""
    papers = json.loads((Path(__file__).resolve().parents[1] / "papers.json").read_text(encoding="utf-8"))["papers"]
    index = load_feed_index()
    missing = [p for p in papers if not p.get("toc_url")]
    matches = [p for p in missing if canonical_doi(p.get("doi")) in index]
    with ThreadPoolExecutor(max_workers=4) as pool:
        verified = list(pool.map(image_is_accessible, [index[canonical_doi(p["doi"])][0] for p in matches]))
        print(f"Incremental feed backfill: {len(matches)} matched missing records; {sum(verified)} accessible graphics")
        for p, ok in zip(matches, verified):
            if ok:
                print(f"New verified historical/feed graphic: {p['doi']} ({p['journal']})")
        batch = [papers[i] for i in sorted(backfill_batch(papers, 20))]
        results = list(pool.map(probe_archive, batch))
    print("Open-access archive probe: " + json.dumps(Counter(status for _, status in results), sort_keys=True))
    for doi, status in results:
        if status == "verified":
            print(f"New verified OA archive graphic: {doi}")

if __name__ == "__main__":
    main()
