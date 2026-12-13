"""Find explicitly labelled graphical abstracts in open-access historical articles.

Use Europe PMC's public search and full-text XML service. Match exact DOI and
accept only graphical-abstract elements, never a regular Figure 1. Image URLs
are verified by the caller; no article or image files are republished.
"""
import re
import xml.etree.ElementTree as ET
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen
import json

from publisher_toc import UA, canonical_doi, local_name, EXPLICIT_LABEL, public_image_url

BASE = "https://www.ebi.ac.uk/europepmc/webservices/rest"


def get_bytes(url, limit):
    """Read bounded public metadata with a timeout."""
    with urlopen(Request(url, headers={"User-Agent": UA}), timeout=12) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Response exceeds size limit")
    return raw


def graphical_refs(raw, doi):
    """Return graphics explicitly associated with the article's graphical abstract."""
    # Public JATS may contain a standard external DTD. ElementTree does not
    # fetch external DTDs; reject entity declarations to avoid expansion.
    if re.search(br"<!\s*ENTITY\b", raw, re.I):
        return []
    root = ET.fromstring(raw)
    article = root if local_name(root.tag) == "article" else next(
        (n for n in root if local_name(n.tag) == "article"), None)
    if article is None:
        return []
    meta = next((n for n in article.iter() if local_name(n.tag) == "article-meta"), None)
    if meta is None or not any(
        local_name(n.tag) == "article-id" and n.get("pub-id-type") == "doi"
        and canonical_doi(n.text) == doi for n in meta
    ):
        return []
    refs = set()
    for node in article.iter():
        name = local_name(node.tag)
        if name not in {"abstract", "fig", "sec", "boxed-text"}:
            continue
        label = " ".join(str(node.get(k) or "") for k in ("abstract-type", "fig-type", "sec-type", "content-type"))
        label += " " + " ".join("".join(n.itertext()) for n in node
                               if local_name(n.tag) in {"title", "label"})
        if label.strip().lower() not in {"graphical", "graphical abstract", "toc"} and not EXPLICIT_LABEL.search(label):
            continue
        for n in node.iter():
            if local_name(n.tag) != "graphic":
                continue
            href = next((v for k, v in n.attrib.items() if local_name(k) == "href"), "")
            if href:
                refs.add(href)
    return sorted(refs)


def archive_graphics(doi):
    """Resolve explicit public OA graphical-abstract image references by exact DOI."""
    if not doi:
        return []
    query = urlencode({"query": 'DOI:"' + doi + '" AND OPEN_ACCESS:Y', "format": "json", "pageSize": 10})
    payload = json.loads(get_bytes(BASE + "/search?" + query, 1_000_000))
    rows = payload.get("resultList", {}).get("result", [])
    for row in rows:
        pmc = row.get("pmcid", "")
        if canonical_doi(row.get("doi")) != doi or not re.fullmatch(r"PMC\d+", pmc):
            continue
        if row.get("isOpenAccess") != "Y":
            continue
        source = BASE + "/" + pmc + "/fullTextXML"
        refs = graphical_refs(get_bytes(source, 8_000_000), doi)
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
