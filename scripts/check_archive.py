"""Reject archive regressions before publishing the generated dataset."""

import json
import subprocess
import sys
from pathlib import Path

from publisher_toc import canonical_doi, matches_image_doi, public_image_url
from validate_toc import is_verified_toc

ROOT = Path(__file__).resolve().parents[1]


def check_archive(previous, current, cache):
    """Check two lists of papers and the feed cache, raising ValueError on data loss.

    Title keys are used only to protect legacy DOI-less records. No data is merged.
    """
    if not current or len(current) < len(previous):
        raise ValueError("Archive is empty or has shrunk")
    records, owners = {}, {}
    for paper in current:
        doi = canonical_doi(paper.get("doi"))
        key = doi or paper["title"]
        if key in records or (paper.get("doi") and not doi):
            raise ValueError(f"Invalid or duplicate identifier: {key}")
        records[key] = paper
        image = paper.get("toc_url")
        backup = paper.get("toc_backup_url")
        if backup:
            if (not image or image == backup or not paper.get("toc_backup_source")
                    or not paper.get("toc_backup_checked") or public_image_url(backup, "") != backup
                    or not matches_image_doi(backup, doi)
                    or not is_verified_toc({"toc_url": backup, "toc_kind": "graphical abstract"})
                    or owners.setdefault(backup, key) != key):
                raise ValueError(f"Invalid or shared backup TOC: {key}")
        related = paper.get("toc_published_doi")
        if related and (not doi.startswith("10.26434/chemrxiv.") or related == doi
                        or canonical_doi(related) != related):
            raise ValueError(f"Invalid published-version link: {key}")
        if not image:
            continue
        if not is_verified_toc(paper) or not matches_image_doi(image, doi):
            raise ValueError(f"Inconsistent TOC metadata: {key}")
        if owners.setdefault(image, key) != key:
            raise ValueError(f"Image shared across DOIs: {key}")
    for old in previous:
        key = canonical_doi(old.get("doi")) or old["title"]
        if key not in records:
            raise ValueError(f"Lost paper: {key}")
        fresh = records[key]
        for field in ("title_zh", "abstract", "corresponding_authors",
                      "corresponding_affiliations_zh", "date", "added_at", "toc_url",
                      "toc_published_doi", "toc_backup_url"):
            if old.get(field) and not fresh.get(field):
                raise ValueError(f"Lost {field} for {key}")
        if len(old.get("authors", [])) > len(fresh.get("authors", [])):
            raise ValueError(f"Author list shortened: {key}")
        if old.get("toc_url") != fresh.get("toc_url") and fresh.get("toc_url"):
            if fresh.get("toc_status") != "verified" or not fresh.get("toc_source"):
                raise ValueError(f"Unverified image change: {key}")
    for doi, entry in cache.items():
        if (not doi or canonical_doi(doi) != doi or not entry.get("source")
                or not public_image_url(entry.get("image"), "")
                or not matches_image_doi(entry["image"], doi)):
            raise ValueError(f"Invalid cache entry: {doi}")


def main():
    """Compare the working files to a Git revision (default HEAD), failing closed on errors."""
    revision = sys.argv[1] if len(sys.argv) > 1 else "HEAD"
    previous = json.loads(subprocess.check_output(["git", "show", revision + ":papers.json"], cwd=ROOT))
    current = json.loads((ROOT / "papers.json").read_bytes())["papers"]
    cache = json.loads((ROOT / "toc_feed_cache.json").read_bytes())
    check_archive(previous["papers"], current, cache)
    prior = json.loads(subprocess.check_output(["git", "show", revision + ":toc_feed_cache.json"], cwd=ROOT))
    lost = set(prior).difference(cache)
    if lost:
        raise ValueError(f"Lost {len(lost)} indexed DOIs, including {min(lost)}")
    print(f"Archive integrity passed: {len(current)} papers, {len(cache)} cached candidates")


if __name__ == "__main__":
    main()
