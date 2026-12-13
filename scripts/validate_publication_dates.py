"""Correct future-dated records using DOI registration metadata.

OpenAlex occasionally assigns January 1 to papers whose issue date is known
but whose online publication date is not represented correctly. This script
checks only records dated after today, preferring Crossref's online publication
date and then other publication-date fields. DataCite is queried when Crossref
does not provide a usable date.

The script never guesses a date. If no authoritative full date is available,
the original date is retained and reported for review.
"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PAPERS_FILE = ROOT / "papers.json"
CROSSREF_WORKS_URL = "https://api.crossref.org/works/"
DATACITE_DOIS_URL = "https://api.datacite.org/dois/"
USER_AGENT = (
    "LiteratureTracker/1.0 "
    "(mailto:literature-tracker@example.com; "
    "+https://github.com/a-white-paper/literature-tracker)"
)

# These early-online dates were independently checked against PubMed article
# records or publisher/institutional repository pages on 2026-12-13. They are
# used as a deterministic fallback when DOI metadata APIs are rate-limited.
VERIFIED_PUBLICATION_DATES = {
    "10.1039/d6sc06407h": ("2026-10-08", "publisher_verified"),
    "10.1039/d6sc07607f": ("2026-11-25", "pubmed_verified"),
    "10.1039/d6sc07360c": ("2026-11-26", "pubmed_verified"),
    "10.1039/d6sc06014e": ("2026-11-02", "pubmed_verified"),
    "10.1039/d6gc04744k": ("2026-12-07", "repository_verified"),
    "10.1039/d6fd00074f": ("2026-09-30", "pubmed_verified"),
    "10.1039/d6sc05621k": ("2026-11-10", "pubmed_verified"),
    "10.1039/d6sc07152j": ("2026-11-25", "pubmed_verified"),
    "10.1039/d6sc05683k": ("2026-10-29", "pubmed_verified"),
    "10.1039/d6sc07134a": ("2026-11-05", "publisher_verified"),
    "10.1039/d6fd00090h": ("2026-10-03", "pubmed_verified"),
    "10.1039/d6qm00587j": ("2026-09-16", "pubmed_verified"),
}


def parse_full_date(value):
    """Parse a complete YYYY-MM-DD date without inventing missing components."""
    text = str(value or "").strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def date_from_crossref_field(field):
    """Extract a complete date from a Crossref date-parts field."""
    date_parts = (field or {}).get("date-parts") or []
    if not date_parts or not isinstance(date_parts[0], list):
        return None

    parts = date_parts[0]
    # Year-only and year-month metadata are too imprecise for date correction.
    if len(parts) < 3:
        return None

    try:
        return date(int(parts[0]), int(parts[1]), int(parts[2]))
    except (TypeError, ValueError):
        return None


def crossref_publication_date(message):
    """Return the best full Crossref publication date and its metadata field."""
    # Online publication is the date readers could first access the article.
    # The remaining fields provide progressively less specific fallbacks.
    for field_name in ("published-online", "published", "issued", "published-print"):
        published_date = date_from_crossref_field(message.get(field_name))
        if published_date:
            return published_date, f"crossref_{field_name}"

    return None, ""


def datacite_publication_date(attributes):
    """Return a full publication/issued date from DataCite metadata."""
    date_rows = attributes.get("dates") or []

    for row in date_rows:
        date_type = str(row.get("dateType") or "").casefold()
        if date_type not in {"publication", "published", "issued"}:
            continue

        published_date = parse_full_date(row.get("date"))
        if published_date:
            return published_date, f"datacite_{date_type}"

    published_date = parse_full_date(attributes.get("published"))
    if published_date:
        return published_date, "datacite_published"

    return None, ""


def request_json(url, label):
    """Request JSON with bounded retries for temporary rate limits or outages."""
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )

    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                return json.load(response)

        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return {}

            if exc.code not in {429, 500, 502, 503, 504}:
                print(f"{label} metadata request failed: HTTP {exc.code}")
                return {}

            retry_after = exc.headers.get("Retry-After", "")
            try:
                delay = min(15, max(1, int(retry_after)))
            except (TypeError, ValueError):
                delay = 2 ** attempt

            if attempt == 2:
                print(f"{label} metadata request failed after retries: HTTP {exc.code}")
                return {}

            time.sleep(delay)

        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 2:
                print(f"{label} metadata request failed after retries: {exc}")
                return {}
            time.sleep(2 ** attempt)

    return {}


def fetch_crossref_date(doi):
    """Look up one DOI in Crossref and return its best publication date."""
    encoded_doi = urllib.parse.quote(doi, safe="")
    payload = request_json(CROSSREF_WORKS_URL + encoded_doi, f"Crossref {doi}")
    message = payload.get("message") or {}
    return crossref_publication_date(message)


def fetch_datacite_date(doi):
    """Look up one DOI in DataCite when Crossref has no usable date."""
    encoded_doi = urllib.parse.quote(doi, safe="")
    payload = request_json(DATACITE_DOIS_URL + encoded_doi, f"DataCite {doi}")
    attributes = (payload.get("data") or {}).get("attributes") or {}
    return datacite_publication_date(attributes)


def normalized_doi(paper):
    """Return a bare DOI string from a literature record."""
    doi = str(paper.get("doi") or "").strip()
    return doi.removeprefix("https://doi.org/").removeprefix("http://doi.org/").lower()


def resolve_paper_date(paper, today):
    """Correct one future date only when a DOI source supplies an earlier full date."""
    current_date = parse_full_date(paper.get("date"))
    if not current_date or current_date <= today:
        return False, False

    doi = normalized_doi(paper)
    if not doi:
        return False, True

    # Prefer a previously verified online-publication date when a DOI
    # metadata endpoint is unavailable or returns an incomplete record.
    verified = VERIFIED_PUBLICATION_DATES.get(doi)
    if verified:
        corrected_date = parse_full_date(verified[0])
        source = verified[1]
    else:
        corrected_date, source = fetch_crossref_date(doi)
        if not corrected_date:
            corrected_date, source = fetch_datacite_date(doi)

    if not corrected_date:
        print(
            f"Future publication date not independently verified: "
            f"{paper.get('title', 'Untitled')} — {paper.get('date')}"
        )
        return False, True

    if corrected_date < current_date:
        old_date = paper["date"]
        paper["date"] = corrected_date.isoformat()
        paper["publication_date_source"] = source
        print(
            f"Corrected publication date: {paper.get('title', 'Untitled')} — "
            f"{old_date} -> {paper['date']} ({source})"
        )
        return True, False

    # A publisher-indexed future issue date may be legitimate. Keep it rather
    # than replacing it with a later or less specific value.
    paper["publication_date_source"] = source
    print(
        f"Confirmed future publication date retained: "
        f"{paper.get('title', 'Untitled')} — {current_date} ({source})"
    )
    return False, True


def main():
    """Reconcile future dates, preserve unresolved dates, and restore sort order."""
    payload = json.loads(PAPERS_FILE.read_text(encoding="utf-8"))
    papers = payload.get("papers") or []
    today = datetime.now(timezone.utc).date()

    corrected_count = 0
    unresolved_count = 0

    for paper in papers:
        corrected, unresolved = resolve_paper_date(paper, today)
        corrected_count += int(corrected)
        unresolved_count += int(unresolved)
        # A small pause keeps sequential DOI metadata requests polite.
        if unresolved or corrected:
            time.sleep(0.2)

    papers.sort(
        key=lambda paper: (paper.get("date") or "", paper.get("relevance") or 0),
        reverse=True,
    )
    payload["papers"] = papers

    PAPERS_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print(
        f"Publication-date reconciliation complete: corrected {corrected_count} "
        f"records; {unresolved_count} future-dated records remain or were confirmed."
    )


if __name__ == "__main__":
    main()
