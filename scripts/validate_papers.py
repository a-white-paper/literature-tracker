"""Validate the generated literature dataset before it is committed.

This is the final data-quality gate in the scheduled workflow. It checks the
record schema, ISO publication dates, duplicate identifiers, bilingual
affiliation-array consistency, and obvious markup/identifier contamination.
Legitimate forthcoming issue dates are reported as warnings, not rejected.
"""

import json
import re
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PAPERS_FILE = ROOT / "papers.json"
HTML_TAG_PATTERN = re.compile(r"<\s*/?\s*[A-Za-z][^>]*>")
LEADING_RECORD_ID_PATTERN = re.compile(r"^\s*\d{3,}\s+")


def normalized_doi(value):
    """Normalize a DOI for duplicate detection."""
    return str(value or "").strip().lower().replace("https://doi.org/", "").replace(
        "http://doi.org/", ""
    )


def normalized_title(value):
    """Normalize a title for duplicate detection without changing its display."""
    return re.sub(r"[^a-z0-9]+", "", str(value or "").casefold())


def validate_papers(papers, today=None):
    """Return separate error and warning lists for a collection of paper records."""
    today = today or date.today()
    errors = []
    warnings = []
    seen_dois = {}
    seen_titles = {}
    future_dates = 0

    if not isinstance(papers, list):
        return ["The 'papers' field must be a JSON array."], warnings

    for index, paper in enumerate(papers):
        label = f"papers[{index}]"

        if not isinstance(paper, dict):
            errors.append(f"{label} is not a JSON object.")
            continue

        title = str(paper.get("title") or "").strip()
        if not title:
            errors.append(f"{label} has no title.")
        else:
            title_key = normalized_title(title)
            if title_key in seen_titles:
                errors.append(
                    f"Duplicate title at {label}; first seen at {seen_titles[title_key]}: {title}"
                )
            else:
                seen_titles[title_key] = label

        raw_date = str(paper.get("date") or "").strip()
        if not raw_date:
            warnings.append(f"{label} has no publication date: {title or 'Untitled'}")
        else:
            try:
                parsed_date = date.fromisoformat(raw_date)
                if parsed_date.isoformat() != raw_date:
                    raise ValueError("date is not canonical YYYY-MM-DD")
                if parsed_date > today:
                    future_dates += 1
            except ValueError:
                errors.append(
                    f"{label} has an invalid publication date {raw_date!r}: "
                    f"{title or 'Untitled'}"
                )

        added_at = str(paper.get("added_at") or "").strip()
        if added_at:
            try:
                parsed_added_at = date.fromisoformat(added_at)
                if parsed_added_at.isoformat() != added_at:
                    raise ValueError("date is not canonical YYYY-MM-DD")
            except ValueError:
                errors.append(f"{label} has an invalid archive entry date {added_at!r}: {title or 'Untitled'}")

        doi = normalized_doi(paper.get("doi"))
        if doi:
            if doi in seen_dois:
                errors.append(
                    f"Duplicate DOI at {label}; first seen at {seen_dois[doi]}: {doi}"
                )
            else:
                seen_dois[doi] = label

        affiliations_en = paper.get("corresponding_affiliations") or []
        affiliations_zh = paper.get("corresponding_affiliations_zh") or []
        if not isinstance(affiliations_en, list) or not isinstance(affiliations_zh, list):
            errors.append(f"{label} has non-array corresponding-affiliation metadata.")
            continue

        if len(affiliations_en) != len(affiliations_zh):
            errors.append(
                f"{label} has mismatched English/Chinese affiliation counts "
                f"({len(affiliations_en)} vs {len(affiliations_zh)})."
            )

        text_fields = [
            ("title_zh", paper.get("title_zh") or ""),
            *[
                (f"corresponding_affiliations_zh[{aff_index}]", value or "")
                for aff_index, value in enumerate(affiliations_zh)
            ],
        ]

        for field_name, value in text_fields:
            if not value:
                continue
            if HTML_TAG_PATTERN.search(str(value)):
                errors.append(f"{label}.{field_name} still contains HTML markup.")
            if LEADING_RECORD_ID_PATTERN.match(str(value)):
                errors.append(f"{label}.{field_name} contains a leading numeric record ID.")

    if future_dates:
        warnings.append(
            f"{future_dates} paper(s) have future publication dates. "
            "These may be legitimate forthcoming issue dates and were not rejected."
        )

    return errors, warnings


def main():
    """Load papers.json, print the validation report, and fail on critical errors."""
    try:
        payload = json.loads(PAPERS_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Cannot read a valid papers.json file: {exc}")
        raise SystemExit(1) from exc

    papers = payload.get("papers") if isinstance(payload, dict) else None
    errors, warnings = validate_papers(papers)

    for warning in warnings:
        print(f"WARNING: {warning}")

    for error in errors:
        print(f"ERROR: {error}")

    if errors:
        print(
            f"Literature data validation failed: {len(errors)} error(s), "
            f"{len(warnings)} warning(s)."
        )
        raise SystemExit(1)

    print(
        f"Literature data validation passed: {len(papers)} records, "
        f"{len(warnings)} warning(s), 0 errors."
    )


if __name__ == "__main__":
    main()
