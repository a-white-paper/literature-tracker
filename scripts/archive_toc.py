"""Find explicitly labelled graphical abstracts in open-access historical articles.

Use current PMC versions and Europe PMC's public services. Match exact DOI and
accept only graphical-abstract elements, never a regular Figure 1. Image URLs
are verified by the caller; no article or image files are republished.
"""
import re
import time
from urllib.error import HTTPError, URLError
import xml.etree.ElementTree as ET
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
import json
from threading import BoundedSemaphore

from pmc_open import BATCH, current_versions, open_graphics

from publisher_toc import UA, canonical_doi, local_name, EXPLICIT_LABEL, public_image_url

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest"
ARCHIVE_SLOTS = BoundedSemaphore(2)
ATTEMPTS = 3
ARCHIVE_TIMEOUT = 18
MAX_RETRY_WAIT = 10


def get_bytes(url, limit):
    """Return at most limit bytes from url, raising on oversize or exhausted retries."""
    for attempt in range(ATTEMPTS):
        delay = 2 ** attempt
        try:
            with urlopen(Request(url, headers={"User-Agent": UA}), timeout=ARCHIVE_TIMEOUT) as response:
                raw = response.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("Response exceeds size limit")
            return raw
        except HTTPError as exc:
            if attempt == ATTEMPTS - 1 or exc.code not in {429, 500, 502, 503, 504}:
                raise
            retry = (exc.headers or {}).get("Retry-After", delay)
            try:
                delay = float(retry)
            except ValueError:
                raise exc
            if not 0 <= delay <= MAX_RETRY_WAIT:
                raise
            time.sleep(max(2 ** attempt, delay))
        except (TimeoutError, URLError):
            if attempt == ATTEMPTS - 1:
                raise
            time.sleep(delay)


def search_archive_batch(dois):
    """Look up up to ten exact DOIs together, avoiding one search per paper."""
    keys = list(dict.fromkeys(d for d in dois if canonical_doi(d) == d and d))
    if not keys:
        return {}
    if len(keys) > 10:
        raise ValueError("Archive search batches are limited to ten DOIs")
    clauses = " OR ".join('DOI:"' + d + '"' for d in keys)
    query = urlencode({"query": "(" + clauses + ") AND OPEN_ACCESS:Y",
                       "format": "json", "pageSize": 100})
    payload = json.loads(get_bytes(BASE + "/search?" + query, 2_000_000))
    rows = {doi: [] for doi in keys}
    for row in payload.get("resultList", {}).get("result", []):
        doi = canonical_doi(row.get("doi"))
        if doi in rows:
            rows[doi].append(row)
    return rows


def europe_rows(dois):
    """Return (records, errors) by DOI using serial Europe PMC search batches."""
    rows, errors = {}, {}
    keys = list(dict.fromkeys(d for d in dois if d))
    for start in range(0, len(keys), 10):
        batch = keys[start:start + 10]
        try:
            rows.update(search_archive_batch(batch))
        except Exception as exc:
            errors.update({doi: type(exc).__name__ for doi in batch})
        if start + 10 < len(keys):
            time.sleep(0.5)
    return rows, errors


def prepare_archive_rows(dois):
    """Return (rows, errors) keyed by DOI, falling back on service failures.

    The ID converter resolves current versions in one request per 40 DOIs.
    An explicit identifier miss is cached separately from a failed request.
    """
    keys = list(dict.fromkeys(d for d in dois if d and canonical_doi(d) == d))
    rows, errors = {}, {}
    for start in range(0, len(keys), BATCH):
        batch = keys[start:start + BATCH]
        try:
            versions = current_versions(batch, get_bytes)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"PMC converter unavailable ({type(exc).__name__}), using Europe PMC")
            fallback, failures = europe_rows(batch)
            rows.update(fallback)
            errors.update(failures)
        else:
            for doi in batch:
                rows[doi] = [{"doi": doi, "version": versions[doi]}] if doi in versions else []
        if start + BATCH < len(keys):
            time.sleep(1)
    return rows, errors


def graphical_refs(raw, doi):
    """Return explicit abstract references from JATS bytes for the exact DOI.

    A dedicated TOC abstract outranks a separate graphical abstract. Preserve
    ambiguity within the same role so callers reject multiple competing images.
    Malformed XML raises ParseError and is retried rather than cached as absent.
    """
    # Public JATS may contain a standard external DTD. ElementTree does not
    # fetch external DTDs; reject entity declarations to avoid expansion.
    if re.search(br"<!\s*ENTITY\b", raw, re.I):
        return []
    root = ET.fromstring(raw)
    article = root if local_name(root.tag) == "article" else next(
        (n for n in root if local_name(n.tag) == "article"), None)
    if article is None:
        return []
    meta = next((n for front in article if local_name(front.tag) == "front"
                 for n in front if local_name(n.tag) == "article-meta"), None)
    if meta is None or {canonical_doi(n.text) for n in meta
                        if local_name(n.tag) == "article-id" and n.get("pub-id-type") == "doi"} != {doi}:
        return []
    # ACS often supplies different renditions in two sibling abstract elements.
    # Trust only the semantic role, never the relative order or file numbers.
    toc_slots = [n for n in meta if local_name(n.tag) == "abstract" and
                 n.get("abstract-type", "").strip().lower() == "toc-graphic"]
    if toc_slots:
        if len(toc_slots) != 1:
            return []
        graphics = [n for n in toc_slots[0] if local_name(n.tag) == "graphic"]
        if len(graphics) != 1:
            return []
        return [value for key, value in graphics[0].attrib.items()
                if local_name(key) == "href" and value.strip()]
    refs = set()
    # Nested sub-articles and cited works must never contribute graphics.
    for node in meta.iter():
        name = local_name(node.tag)
        if name not in {"abstract", "fig", "boxed-text"}:
            continue
        # JATS can repeat the role in both an attribute and a visible title.
        # Test each field separately so "graphical Graphical Abstract" is not lost.
        labels = [node.get(k, "") for k in ("abstract-type", "fig-type", "sec-type", "content-type")]
        labels.extend("".join(n.itertext()) for n in node if local_name(n.tag) in {"title", "label"})
        if not any(label.strip().lower() in {"graphical", "toc"} or EXPLICIT_LABEL.fullmatch(label.strip())
                   for label in labels):
            continue
        for n in node.iter():
            if local_name(n.tag) != "graphic":
                continue
            href = next((v for k, v in n.attrib.items() if local_name(k) == "href"), "")
            if href:
                refs.add(href)
    return sorted(refs)


def archive_graphics(doi, rows=None, diagnostics=None):
    """Return exact-DOI OA links, propagating lookup errors for retry scheduling."""
    with ARCHIVE_SLOTS:
        if rows and rows[0].get("version") and rows[0].get("doi") == doi:
            try:
                return open_graphics(doi, rows[0]["version"], get_bytes, graphical_refs, diagnostics)
            # A transport outage permits a second OA service. A mismatched
            # version, missing manifest entry or bad checksum must fail closed.
            except OSError as exc:
                print(f"PMC manifest lookup failed for {doi}: {type(exc).__name__}")
                fallback = europe_graphics(doi)
                if not fallback:
                    raise
                return fallback
        return europe_graphics(doi, rows)


def europe_graphics(doi, rows=None):
    """Return explicit graphics from Europe PMC OA rows or propagate network errors."""
    if not doi:
        return []
    if rows is None:
        rows = search_archive_batch([doi]).get(doi, [])
    for row in rows:
        pmc = row.get("pmcid", "")
        if canonical_doi(row.get("doi")) != doi or not re.fullmatch(r"PMC\d+", pmc):
            continue
        if row.get("isOpenAccess") != "Y":
            continue
        source = BASE + "/" + pmc + "/fullTextXML"
        refs = graphical_refs(get_bytes(source, 8_000_000), doi)
        if len(refs) != 1:
            continue
        candidates = []
        for ref in refs:
            if ref.startswith("https://"):
                url = public_image_url(ref, "")
                if url:
                    candidates.append((url, source))
            elif re.fullmatch(r"[A-Za-z0-9_.-]+\.(?:jpg|jpeg|png|gif|svg|webp)", ref, re.I):
                ext = ref.rsplit(".", 1)[-1].lower()
                mime = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "svg": "image/svg+xml"}.get(ext, "image/" + ext)
                url = "https://europepmc.org/api/fulltextRepo?" + urlencode(
                    {"pmcId": pmc, "type": "FILE", "fileName": ref, "mimeType": mime, "version": 1}
                )
                candidates.append((url, source))
        # Ambiguous alternatives are not guessed.
        if len(candidates) == 1:
            return candidates
    return []
