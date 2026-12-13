"""Build a weekly literature report from the public archive and optional AI notes."""

import json
from collections import Counter
from datetime import date, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PAPERS_FILE = ROOT / "papers.json"
AI_FILE = ROOT / "ai_enrichment.json"
OUTPUT_FILE = ROOT / "weekly_report.md"


def week_range(today):
    """Return the Monday-to-Sunday ISO date range containing today."""
    start = today - timedelta(days=today.weekday())
    return start, start + timedelta(days=6)


def canonical_doi(value):
    """Normalize a DOI for matching the separate AI analysis store."""
    return str(value or "").strip().lower().replace("https://doi.org/", "").replace(
        "http://doi.org/", ""
    )


def build_report(papers, ai_notes, today):
    """Create a traceable weekly digest without inventing scientific conclusions."""
    start, end = week_range(today)
    recent = [
        paper for paper in papers
        if start.isoformat() <= str(paper.get("date") or "") <= end.isoformat()
    ]
    recent.sort(key=lambda paper: (paper.get("relevance") or 0, paper.get("date") or ""),
                reverse=True)
    topic_counts = Counter(
        tag for paper in recent for tag in (paper.get("tags") or [])
    )

    lines = [
        "# Literature Tracker — Weekly Literature Report",
        "",
        f"**Reporting period:** {start.isoformat()} to {end.isoformat()}",
        f"**Papers in archive for this period:** {len(recent)}",
        "",
        "## Research-topic distribution",
    ]
    if topic_counts:
        lines.extend(
            f"- {tag}: {count}" for tag, count in topic_counts.most_common()
        )
    else:
        lines.append("- No topic-tagged papers were found for this period.")

    lines.extend(["", "## Selected papers"])
    if not recent:
        lines.append("No papers with publication dates in this reporting week were found.")
    for index, paper in enumerate(recent[:25], start=1):
        doi = canonical_doi(paper.get("doi"))
        ai = ai_notes.get(doi, {})
        lines.extend([
            "",
            f"### {index}. {paper.get('title') or 'Untitled'}",
            "",
            f"- **Journal:** {paper.get('journal') or 'Unknown'}",
            f"- **Publication date:** {paper.get('date') or 'Unknown'}",
            f"- **Relevance score:** {paper.get('relevance') or 0}",
            f"- **Research tags:** {', '.join(paper.get('tags') or []) or 'None'}",
        ])
        if doi:
            lines.append(f"- **DOI:** https://doi.org/{doi}")
        if paper.get("toc_url"):
            lines.append(f"- **TOC graphic:** {paper['toc_url']}")
        if ai.get("summary_zh"):
            lines.extend(["", "**AI-assisted Chinese summary**", "", ai["summary_zh"]])
            points = ai.get("novelty_points") or []
            if points:
                lines.extend(["", "**Potential contributions (verify against the full paper)**"])
                lines.extend("- " + point for point in points)
            if ai.get("significance_zh"):
                lines.extend(["", "**Research significance**", "", ai["significance_zh"]])
        elif paper.get("abstract"):
            lines.extend([
                "",
                "**Publisher / indexed abstract excerpt**",
                "",
                str(paper["abstract"]).replace("\n", " ")[:900],
            ])

    lines.extend([
        "",
        "## Interpretation notes",
        "",
        "- Topic counts are based on the tracker’s existing tags, not a comprehensive bibliometric analysis.",
        "- AI-assisted notes, when present, are generated from title and abstract metadata and require full-text verification.",
        "- Potential-contribution points are not claims of priority or verified novelty.",
        "- This report covers the papers currently present in the tracker archive for the reporting week.",
        "",
    ])
    return "\n".join(lines)


def main():
    """Load archive data and write the current weekly report."""
    archive = json.loads(PAPERS_FILE.read_text(encoding="utf-8"))
    ai_store = json.loads(AI_FILE.read_text(encoding="utf-8")) if AI_FILE.exists() else {}
    ai_notes = ai_store.get("papers", {}) if isinstance(ai_store, dict) else {}
    report = build_report(archive.get("papers", []), ai_notes, date.today())
    OUTPUT_FILE.write_text(report, encoding="utf-8")
    print("Weekly report generated: " + str(OUTPUT_FILE.name))


if __name__ == "__main__":
    main()
