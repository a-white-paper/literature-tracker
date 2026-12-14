"""Resolve current, open PMC article versions and their listed media on AWS."""

import json
import hashlib
import re
from urllib.parse import parse_qs, urlencode, urlparse

CONVERTER = "https://pmc.ncbi.nlm.nih.gov/tools/idconv/api/v1/articles/"
BUCKET = "pmc-oa-opendata"
PUBLIC = f"https://{BUCKET}.s3.amazonaws.com/"
BATCH = 40  # Keep encoded DOI lists well below URL limits for typical journals.
METADATA_LIMIT = 2_000_000
XML_LIMIT = 8_000_000


def current_versions(dois, read):
    """Return DOI-to-current-version mappings for a batch using bounded read(url, limit).

    Raise ValueError on an incomplete response, never cache a transport failure as a miss.
    Network and JSON errors propagate to the batch fallback.
    """
    query = urlencode({"ids": ",".join(dois), "idtype": "doi", "versions": "yes",
                       "format": "json", "tool": "LiteratureTracker"})
    records = json.loads(read(CONVERTER + "?" + query, METADATA_LIMIT))["records"]
    requested = {str(r.get("requested-id", "")).lower() for r in records}
    if requested != set(dois):
        raise ValueError("Incomplete PMC ID response")
    versions = {}
    for row in records:
        doi = row["requested-id"].lower()
        if (row.get("doi") or "").lower() != doi:
            continue
        # A PMCID may have multiple versions. Never assume version one or
        # silently fall back to a manuscript superseded by the publisher.
        current = [v["pmcid"] for v in row.get("versions", [])
                   if v.get("current") is True and (v.get("doi") or "").lower() == doi
                   and re.fullmatch(r"PMC\d+\.\d+", v.get("pmcid", ""))
                   and v["pmcid"].split(".")[0] == row.get("pmcid")]
        if len(current) == 1:
            versions[doi] = current[0]
    return versions


def open_graphics(doi, version, read, extract, diagnostics=None):
    """Return verified-provenance (URL, XML source) pairs or [] for an OA article.

    Use read(url, limit) and extract(xml, doi) to share JATS validation with
    Europe PMC. Raise ValueError for inconsistent versions or media manifests.
    """
    if not re.fullmatch(r"PMC\d+\.\d+", version):
        raise ValueError("Invalid PMC version")
    base = PUBLIC + version + "/" + version
    meta = json.loads(read(base + ".json", METADATA_LIMIT))
    if (f"{meta['pmcid']}.{meta['version']}" != version
            or (meta.get("doi") or "").lower() != doi):
        raise ValueError("Inconsistent PMC metadata")
    if meta.get("is_pmc_openaccess") is not True or meta.get("is_retracted") is not False:
        if diagnostics is not None:
            diagnostics["toc_archive_result"] = "ineligible_media"
        return []
    source = base + ".xml"
    refs = extract(read(source, XML_LIMIT), doi)
    if len(refs) != 1:
        return []
    # Require exact membership in this version's published manifest, including
    # the extension. Never infer an asset from its figure number or stem.
    ref = refs[0]
    if not re.fullmatch(r"[\w.-]+\.(?:png|jpe?g|gif|webp|svg)", ref, re.I):
        return []
    key = version + "/" + ref
    for media in meta.get("media_urls") or []:
        uri = urlparse(media)
        if uri.scheme == "s3" and uri.netloc == BUCKET and uri.path == "/" + key:
            # S3 serves these assets as binary/octet-stream. Require the
            # Europe PMC rendering to match the manifest byte for byte.
            checksum = parse_qs(uri.query).get("md5", [""])[0]
            ext = ref.rsplit(".", 1)[1].lower()
            mime = {"jpg": "image/jpeg", "svg": "image/svg+xml"}.get(ext, "image/" + ext)
            url = "https://europepmc.org/api/fulltextRepo?" + urlencode({
                "pmcId": meta["pmcid"], "type": "FILE", "fileName": ref,
                "mimeType": mime, "version": meta["version"],
            })
            if hashlib.md5(read(url, XML_LIMIT), usedforsecurity=False).hexdigest() != checksum:
                raise ValueError("PMC file checksum mismatch")
            return [(url, source)]
    raise ValueError("Graphical abstract missing from PMC manifest")
