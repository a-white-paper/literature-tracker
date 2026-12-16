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
import hashlib
import re
import subprocess
from collections import Counter
from datetime import datetime, timezone, timedelta
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

from publisher_toc import (
    GraphicHTMLParser, canonical_doi, load_feed_index, publisher_family,
    image_access_status, retain_recent_feed_links, http_status, matches_image_doi,
    verified_feed_links, springer_abstract_images, elsevier_graphic, mdpi_graphic,
)
from validate_toc import is_verified_toc
from feed_history import history_index
from archive_toc import archive_graphics, prepare_archive_rows


ROOT = Path(__file__).resolve().parents[1]
PAPERS_FILE = ROOT / "papers.json"

MAX_WORKERS = 4
REQUEST_TIMEOUT = 15
BACKFILL_LIMIT = 60
MISS_DAYS = 14
MIN_MISS_DAYS = 7
RUNS_PER_DAY = 2
RECHECK_DAYS = 7
MAX_FAILURE_DAYS = 7
DENIAL_RETRY_DAYS = 3
# Reserve most of the 60 slots for fresh DOI and archive work. Page retries
# can involve several publisher requests, unlike a single batched PMC query.
PAGE_RETRY_LIMIT = 10
BACKUP_LIMIT = 12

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
            cwd=ROOT, encoding="utf-8", stderr=subprocess.DEVNULL,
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

    if doi_lower.startswith("10.1007/") and suffix:
        add_unique_url(urls, f"https://link.springer.com/article/{doi}")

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


def crossref_article_pages(doi, graphics=None):
    """Return registered landing pages and optionally collect DOI-bound GA candidates.

    Share the metadata request with the standard page lookup. A failed Crossref
    request leaves other sources available for the caller.
    """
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

        if graphics is not None:
            image = elsevier_graphic(doi.lower(), message)
            if image:
                graphics.append((image, api_url))

        resource = message.get("resource") or {}
        primary = resource.get("primary") or {}
        add_unique_url(urls, primary.get("URL"))

        # Crossref sometimes exposes full-text links even when the main URL is
        # only a DOI resolver. HTML links are especially useful for TOC parsing.
        for item in message.get("link") or []:
            if not isinstance(item, dict):
                continue
            content_type = str(item.get("content-type") or "").lower()
            # The page parser consumes HTML only. PDF and XML mining endpoints
            # can require separate credentials and give misleading 403s.
            if "html" in content_type:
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


def article_pages(paper, graphics=None):
    """Build ordered article links for paper and optionally collect graphic pairs."""
    urls = []
    doi = normalized_doi(paper)

    if doi:
        for value in publisher_url_candidates(doi):
            add_unique_url(urls, value)

        add_unique_url(urls, datacite_article_page(doi))

        for value in crossref_article_pages(doi, graphics):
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


class PublisherChallenge(Exception):
    """A publisher returned an explicit access challenge with HTTP 200."""


def page_image_candidates(page_url, family, doi):
    """Return explicit images only for an exact article DOI. Propagate HTTP errors."""
    request = Request(page_url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml",
    })
    with urlopen(request, timeout=REQUEST_TIMEOUT) as response:
        final_url = response.geturl()
        if "html" not in response.headers.get("Content-Type", "").lower():
            return []
        html = response.read(3_500_000).decode("utf-8", errors="replace")

    # Thieme returns a waiting page with a successful HTTP status instead of
    # article HTML. Record the block and leave it alone until normal backoff.
    if (urlparse(final_url).hostname in {"www.thieme-connect.com", "www.thieme-connect.de"}
            and "This process is protecting Thieme-Connect" in html):
        raise PublisherChallenge()
    parser = GraphicHTMLParser(final_url, family)
    parser.feed(html)
    if not doi or parser.article_dois != {doi}:
        return []
    if family == "springer":
        return springer_abstract_images(html, final_url, doi)
    return [url for url in dict.fromkeys(parser.images) if matches_image_doi(url, doi)]


def valid_candidate(url):
    """Apply the same conservative URL and type policy as final validation."""
    return is_verified_toc({"toc_url": url, "toc_kind": "graphical abstract"})


def display_status(reason):
    """Map the precise reason code to the corresponding website message key."""
    if reason == "PublisherChallenge" or reason.endswith(("http_403", "http_403_challenge", "authentication_required")):
        return "access_denied"
    if reason in {"expired_url", "http_404", "http_410", "invalid_url", "invalid_image_response"}:
        return "image_unreachable"
    return "request_failed"


def archive_lookup(doi, rows, error, info):
    """Return OA candidates and record a cacheable outcome or a retryable error in info."""
    info["toc_archive_checked"] = datetime.now(timezone.utc).isoformat()
    try:
        info.pop("toc_archive_result", None)
        candidates = [] if error else archive_graphics(doi, rows, info)
    except Exception as exc:
        error = http_status(exc) if isinstance(exc, HTTPError) else type(exc).__name__
        candidates = []
    if error:
        info.update(toc_archive_error=error, toc_archive_result="failed")
    elif candidates:
        info["toc_archive_result"] = "matched"
    else:
        info.setdefault("toc_archive_result", "no_explicit_graphic" if rows else "no_archive_match")
    return candidates


def extract_toc_for_paper(paper, cache, feed_index, diagnostics=None, backfill=False, archive_rows=None, archive_error=None, retry_page=False):
    """Return a verified link; record why retrieval did not succeed if requested."""
    info = diagnostics if diagnostics is not None else {}
    doi = canonical_doi(paper.get("doi"))
    match = feed_index.get(doi)
    previous = next((cache[key] for key in paper_cache_keys(paper) if key in cache), None)
    if is_verified_toc(paper):
        previous = (paper["toc_url"], paper["toc_kind"], paper.get("toc_source", ""))
    checked = {}

    def verified(image, source, kind="graphical abstract"):
        """Return a validated tuple or None, making only one check per distinct URL."""
        if image in checked:
            return None
        if not valid_candidate(image) or not matches_image_doi(image, doi):
            checked[image] = "invalid_url"
            return None
        checked[image] = image_access_status(image)
        if checked[image] == "verified":
            info["toc_status"] = "verified"
            return image, kind, source
        return None

    # Keep a working archive URL even when a fresh feed issues a new signature.
    if previous and (result := verified(previous[0], previous[2], previous[1])):
        return result
    # A stored backup can outlive the feed entry that supplied it. Only rotate
    # on a definite failure, never on a temporary runner block or timeout.
    backup = paper.get("toc_backup_url")
    if (previous and previous[0] == paper.get("toc_url")
            and checked[previous[0]] in {"http_404", "http_410", "expired_url", "invalid_image_response"}
            and backup and paper.get("toc_backup_source") and paper.get("toc_backup_checked")
            and paper.get("toc_checked") and paper.get("toc_source")
            and (result := verified(backup, paper["toc_backup_source"]))):
        return result
    if match and (result := verified(*match)):
        return result

    if backfill:
        for image, source in archive_lookup(doi, archive_rows, archive_error, info):
            if result := verified(image, source):
                return result
            info["toc_archive_error"] = checked[image]

    # A generic social preview is never a graphical abstract.
    family = publisher_family(doi)
    errors = []
    # Do not hammer publisher pages between rotations or repeat an image denial.
    inspect_page = not checked and (backfill or retry_page or (not paper.get("toc_status") and "toc_url" not in paper))
    metadata_error = None
    if inspect_page and doi.startswith("10.3390/"):
        try:
            asset = mdpi_graphic(doi)
        except Exception as exc:
            asset = None
            if not isinstance(exc, HTTPError) or exc.code not in {404, 410}:
                metadata_error = http_status(exc) if isinstance(exc, HTTPError) else type(exc).__name__
        if asset:
            if result := verified(*asset):
                return result
            # An optional publisher slot can be empty. No link was ever
            # advertised, so this does not prove that an image is broken.
            if checked[asset[0]] in {"http_404", "http_410"}:
                del checked[asset[0]]
    graphics = []
    pages = article_pages(paper, graphics) if inspect_page else []
    for image, source in graphics:
        if result := verified(image, source):
            return result
    for page_url in pages:
        try:
            candidates = page_image_candidates(page_url, family, doi)
        except Exception as exc:
            errors.append(http_status(exc) if isinstance(exc, HTTPError) else type(exc).__name__)
            continue
        if len(candidates) == 1 and (result := verified(candidates[0], page_url)):
            return result

    # A missing article landing page is not evidence of a broken image.
    page_error = next(iter(errors), None)
    failures = (("image", next(iter(checked.values()), None)),
                ("archive", info.get("toc_archive_error")), ("article_page", page_error),
                ("publisher_metadata", metadata_error))
    stage, reason = next(((s, r) for s, r in failures if r), (None, None))
    if reason:
        info.update(toc_reason=reason, toc_failure_stage=stage)
        info["toc_status"] = "previously_verified" if previous else display_status(reason)
        if stage != "image" and info["toc_status"] == "image_unreachable":
            info["toc_status"] = "request_failed"
        if stage == "article_page":
            info["toc_page_failures"] = paper.get("toc_page_failures", int(retry_page)) + 1
    elif not inspect_page and not backfill:
        info["toc_status"] = paper.get("toc_status") or "pending"
    else:
        info["toc_status"] = "not_found" if backfill or retry_page else "pending"
    return previous or ("", "", "")


def archive_delay(doi, failures):
    """Return a stable retry interval for a DOI, or exponential backoff for errors.

    Spread successful misses over half-day slots. A large import on one day
    should not cause every record to come due again in the same run.
    """
    if failures:
        return timedelta(days=min(MAX_FAILURE_DAYS, 2 ** min(failures - 1, 3)))
    slots = (MISS_DAYS - MIN_MISS_DAYS) * RUNS_PER_DAY + 1
    seed = hashlib.sha256(doi.encode("utf-8")).digest()[:4]
    slot = int.from_bytes(seed, "big") % slots
    return timedelta(days=MIN_MISS_DAYS + slot / RUNS_PER_DAY)


def spread_previous_misses(papers):
    """Move only legacy 14-day misses earlier in place, preserving failures and original checks."""
    for paper in papers:
        if (paper.get("toc_url") or paper.get("toc_archive_failures") or paper.get("toc_archive_error")
                or paper.get("toc_archive_result") not in {"no_archive_match", "no_explicit_graphic", "ineligible_media"}):
            continue
        doi = canonical_doi(paper.get("doi"))
        try:
            checked = datetime.fromisoformat(paper.get("toc_archive_checked") or "")
            retry = datetime.fromisoformat(paper.get("toc_archive_retry") or "")
        except (TypeError, ValueError):
            continue
        if not doi or not checked.tzinfo or not retry.tzinfo:
            continue
        # Earlier releases computed retry from the start of the HTTP batch.
        # Accept the small start-to-finish difference, never delay a sooner retry.
        if abs((retry - checked) - timedelta(days=MISS_DAYS)) < timedelta(minutes=30):
            paper["toc_archive_retry"] = min(retry, checked + archive_delay(doi, 0)).isoformat()


def europe_asset(paper):
    """Recognize the Europe PMC file service, excluding unrelated paths and domains."""
    url = urlparse(paper.get("toc_url") or "")
    return url.netloc == "europepmc.org" and url.path == "/api/fulltextRepo"


def enrich_one(index, paper, cache, feed_index, backfill=False, archive_rows=None, archive_error=None, retry_page=False):
    """Return (index, paper) with TOC fields only, preserving prior successes on failure.

    The DOI-keyed cache and feed index are read-only. A due archive batch may
    supply rows or a search error. New signatures bypass a previous denial delay.
    """
    now = datetime.now(timezone.utc)
    # XML-only links can expire when PMC finalizes its actual media manifest.
    legacy = europe_asset(paper) and (paper.get("toc_source") or "").endswith("/fullTextXML")
    interval = 1 if legacy else RECHECK_DAYS
    if (is_verified_toc(paper) and paper.get("toc_status") == "verified"
            and paper.get("toc_checked", "") > (now - timedelta(days=interval)).isoformat()):
        return index, paper
    match = feed_index.get(canonical_doi(paper.get("doi")))
    fingerprint = hashlib.sha256(match[0].encode()).hexdigest() if match else ""
    if not backfill and not retry_page:
        if (not paper.get("toc_url") and paper.get("toc_status") and not match
                and not any(key in cache for key in paper_cache_keys(paper))):
            return index, paper
        if (display_status(paper.get("toc_reason", "")) == "access_denied"
                and paper.get("toc_denied_link", "") == fingerprint
                and paper.get("toc_checked", "") > (now - timedelta(days=DENIAL_RETRY_DAYS)).isoformat()):
            return index, paper
    info = {"toc_checked": now.isoformat()}
    toc_url, toc_kind, toc_source = extract_toc_for_paper(
        paper, cache, feed_index, info, backfill, archive_rows, archive_error, retry_page)
    enriched = dict(paper)
    enriched.pop("toc_reason", None)
    enriched.pop("toc_failure_stage", None)
    enriched.pop("toc_denied_link", None)
    enriched.pop("toc_page_failures", None)
    if fingerprint and display_status(info.get("toc_reason", "")) == "access_denied":
        info["toc_denied_link"] = fingerprint
    if "toc_archive_checked" in info:
        enriched.pop("toc_archive_error", None)
        failures = paper.get("toc_archive_failures", 0) + 1 if info.get("toc_archive_error") else 0
        info["toc_archive_failures"] = failures
        delay = archive_delay(canonical_doi(paper.get("doi")), failures)
        info["toc_archive_retry"] = (now + delay).isoformat()
    elif (europe_asset(paper) and paper.get("toc_status") == "verified"
          and info.get("toc_reason") in {"http_404", "http_410", "http_500", "invalid_image_response"}):
        # Queue one fresh version lookup on the next bounded archive pass.
        # Further failures retain the normal archive backoff.
        info["toc_archive_retry"] = now.isoformat()
    if (europe_asset(paper) and toc_url and toc_url != paper["toc_url"]
            and info["toc_status"] == "verified" and toc_url != paper.get("toc_backup_url")):
        enriched.update(toc_previous_url=paper["toc_url"], toc_previous_source=paper.get("toc_source", ""),
                        toc_previous_reason=paper.get("toc_reason") or "replaced")
    if paper.get("toc_status") != info["toc_status"]:
        print(f"TOC {paper.get('doi')}: {paper.get('toc_status')} -> {info['toc_status']} ({info.get('toc_reason', toc_source)})")
    # If a recheck promotes the independently verified backup, preserve
    # the former primary as the alternative. Do not count it a second time.
    if toc_url and toc_url == paper.get("toc_backup_url") and paper.get("toc_url"):
        enriched.update(toc_backup_url=paper["toc_url"], toc_backup_source=paper["toc_source"],
                        toc_backup_checked=paper["toc_checked"])
    enriched.update(toc_url=toc_url, toc_kind=toc_kind, toc_source=toc_source, **info)
    return index, enriched


def backfill_batch(papers, limit=BACKFILL_LIMIT):
    """Rotate a bounded historical search through previously unresolved papers."""
    now = datetime.now(timezone.utc).isoformat()
    pending = [i for i, paper in enumerate(papers)
               if (not paper.get("toc_url") or paper.get("toc_status") == "previously_verified")
               and (paper.get("toc_archive_retry") or "") <= now]
    pending.sort(key=lambda i: (papers[i].get("toc_archive_checked") or "", papers[i].get("date") or ""))
    return set(pending[:limit])


def page_retry_batch(papers, backfill, feed_index, now=None):
    """Return due page-only indices outside the active archive and feed work.

    Use the last check for legacy records whose PMC miss hid a page failure.
    Missing or malformed dates are left to normal archive rotation. Limit
    repeated denials more strictly than timeouts and never retry in place.
    """
    now = now or datetime.now(timezone.utc)
    due = []
    for index, paper in enumerate(papers):
        status = paper.get("toc_status")
        if (status not in {"access_denied", "request_failed"} or paper.get("toc_url")
                or index in backfill or paper.get("toc_archive_error")
                or paper.get("toc_failure_stage") not in {None, "article_page"}
                or paper.get("toc_denied_link") or canonical_doi(paper.get("doi")) in feed_index
                or paper.get("toc_archive_result") not in {"no_archive_match", "no_explicit_graphic", "ineligible_media"}):
            continue
        try:
            checked = datetime.fromisoformat(paper.get("toc_checked") or "")
        except (ValueError, TypeError):
            continue
        if checked.tzinfo is None:
            continue
        failures = max(1, paper.get("toc_page_failures", 1))
        initial = DENIAL_RETRY_DAYS if status == "access_denied" else 1
        delay = min(MAX_FAILURE_DAYS, initial * 2 ** min(3, failures - 1))
        retry_at = checked + timedelta(days=delay)
        if retry_at <= now:
            due.append((retry_at, index))
    limit = min(PAGE_RETRY_LIMIT, max(0, BACKFILL_LIMIT - len(backfill)))
    # Many papers were denied seconds apart by the same publisher. Spread
    # due retries across DOI registrants before using a second slot for one.
    # Preserve the oldest deadline within each group and the full budget.
    counts = Counter()
    ordered = []
    for retry_at, index in sorted(due):
        prefix = canonical_doi(papers[index].get("doi")).partition("/")[0]
        ordered.append((counts[prefix], retry_at, index))
        counts[prefix] += 1
    return {index for _, _, index in sorted(ordered)[:limit]}


def backup_batch(papers, limit=BACKUP_LIMIT, now=None):
    """Rotate independent archive checks without consuming the missing-paper budget."""
    now = now or datetime.now(timezone.utc)
    candidates = []
    for index, paper in enumerate(papers):
        doi = canonical_doi(paper.get("doi"))
        if (not doi or not is_verified_toc(paper) or paper.get("toc_backup_url")
                or urlparse(paper["toc_url"]).hostname == "europepmc.org"):
            continue
        try:
            retry = datetime.fromisoformat(paper.get("toc_backup_retry") or "")
            if retry.tzinfo and retry > now:
                continue
        except (ValueError, TypeError):
            pass
        candidates.append((paper.get("toc_backup_scanned") or "", not doi.startswith("10.1002/"), doi, index))
    return [index for _, _, _, index in sorted(candidates)[:limit]]


def collect_backups(papers):
    """Attach checked Europe PMC links only, keeping primary metadata and schedules intact."""
    indices = backup_batch(papers)
    if not indices:
        return
    dois = [canonical_doi(papers[i]["doi"]) for i in indices]
    rows, errors = prepare_archive_rows(dois)
    owners = {p.get(k) for p in papers for k in ("toc_url", "toc_backup_url")}
    added = 0
    for index, doi in zip(indices, dois):
        paper = papers[index]
        info = {}
        links = archive_lookup(doi, rows.get(doi, []), errors.get(doi), info)
        now = datetime.now(timezone.utc)
        outcome = info["toc_archive_result"]
        if len(links) == 1:
            image, source = links[0]
            if (urlparse(image).netloc == "europepmc.org" and image not in owners
                    and source and valid_candidate(image) and matches_image_doi(image, doi)):
                outcome = image_access_status(image)
                if outcome == "verified":
                    paper.update(toc_backup_url=image, toc_backup_source=source, toc_backup_checked=now.isoformat())
                    owners.add(image)
                    added += 1
            else:
                outcome = "not_independent"
        if outcome == "matched":
            outcome = "ambiguous"
        wait = timedelta(days=DENIAL_RETRY_DAYS) if outcome == "failed" or links else archive_delay(doi, 0)
        paper.update(toc_backup_scanned=now.isoformat(), toc_backup_result=outcome)
        if outcome == "verified":
            paper.pop("toc_backup_retry", None)
        else:
            paper["toc_backup_retry"] = (now + wait).isoformat()
    print(f"TOC backup search: {len(indices)} checked, {added} independent images added")


def refresh_index(papers, cache_path, include_history=False):
    """Retain live feed candidates and recent historical matches, keyed by DOI.

    An index-only run never queries mirrors, downloads images or changes papers.
    Full updates can retrieve older candidates for papers admitted months later.
    """
    live = load_feed_index()
    wanted = {canonical_doi(p.get("doi")) for p in papers if not p.get("toc_url")}
    direct = retain_recent_feed_links(live, cache_path, wanted=wanted)
    history = history_index(papers, direct) if include_history else {}
    if history:
        direct = retain_recent_feed_links({}, cache_path, wanted=wanted, history=history)
    print(f"TOC index: {len(live)} live links, {len(history)} historical additions, "
          f"{len(json.loads(cache_path.read_bytes()))} stored DOIs")
    return direct


def main():
    """Load papers.json, enrich its records concurrently, and save it back."""
    payload = json.loads(PAPERS_FILE.read_text(encoding="utf-8"))
    papers = payload.get("papers") or []
    cache_path = ROOT / "toc_feed_cache.json"
    cache = verified_feed_links(cache_path)
    cache.update(load_previous_image_cache())
    feed_index = refresh_index(papers, cache_path, include_history=True)

    spread_previous_misses(papers)
    backfill = backfill_batch(papers)
    page_retries = page_retry_batch(papers, backfill, feed_index)
    print(f"Publisher page retries outside archive batch: {len(page_retries)}")
    print(f"Open-access archive backfill batch: {len(backfill)} records")
    archive_rows, archive_errors = prepare_archive_rows([canonical_doi(papers[i].get("doi")) for i in sorted(backfill)])
    print(f"Archive search: {len(archive_rows)} resolved searches, {len(archive_errors)} failed searches")
    enriched = [None] * len(papers)
    found_count = 0
    graphical_abstract_count = 0

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = [
            executor.submit(enrich_one, index, paper, cache, feed_index, index in backfill,
                            archive_rows.get(canonical_doi(paper.get("doi")), []),
                            archive_errors.get(canonical_doi(paper.get("doi"))),
                            retry_page=index in page_retries)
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

    collect_backups(enriched)
    payload["papers"] = enriched
    PAPERS_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    print("TOC diagnostic counts: " + json.dumps(Counter(p.get("toc_status", "unknown") for p in enriched), sort_keys=True))
    print(
        f"TOC enrichment complete: {found_count}/{len(papers)} papers have a "
        f"visual ({graphical_abstract_count} identified graphical abstracts); "
        f"publisher feed DOI matches available: {len(feed_index)}."
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index-only", action="store_true", help="Only archive public feed candidates")
    if parser.parse_args().index_only:
        refresh_index([], ROOT / "toc_feed_cache.json")
    else:
        main()
