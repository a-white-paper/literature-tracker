"""Normalize bilingual affiliation cards and repair known translation artifacts.

This final formatting stage runs after metadata enrichment. It applies curated
Chinese institution names, removes HTML/record-ID contamination, and enforces
the display convention "机构，国家". It never changes the selected author or
the underlying English affiliation source.
"""

import json
from pathlib import Path

from institution_names import (
    clean_chinese_institution,
    clean_display_text,
    has_chinese,
    institution_name_zh,
)


ROOT = Path(__file__).resolve().parents[1]
PAPERS_FILE = ROOT / "papers.json"

COUNTRY_NAMES_ZH = {
    "Austria": "奥地利",
    "Australia": "澳大利亚",
    "Belgium": "比利时",
    "Brazil": "巴西",
    "Canada": "加拿大",
    "Switzerland": "瑞士",
    "China": "中国",
    "Czech Republic": "捷克",
    "Germany": "德国",
    "Denmark": "丹麦",
    "Spain": "西班牙",
    "Finland": "芬兰",
    "France": "法国",
    "United Kingdom": "英国",
    "Greece": "希腊",
    "Hong Kong": "中国香港",
    "Hungary": "匈牙利",
    "Ireland": "爱尔兰",
    "Israel": "以色列",
    "India": "印度",
    "Italy": "意大利",
    "Japan": "日本",
    "South Korea": "韩国",
    "Mexico": "墨西哥",
    "Netherlands": "荷兰",
    "Norway": "挪威",
    "New Zealand": "新西兰",
    "Poland": "波兰",
    "Portugal": "葡萄牙",
    "Romania": "罗马尼亚",
    "Russia": "俄罗斯",
    "Saudi Arabia": "沙特阿拉伯",
    "Sweden": "瑞典",
    "Singapore": "新加坡",
    "Türkiye": "土耳其",
    "Taiwan": "中国台湾",
    "United States": "美国",
    "South Africa": "南非",
}


def split_structured_affiliation(affiliation):
    """Return institution and country when the English value has a known suffix."""
    affiliation = clean_display_text(affiliation)
    for country_en in sorted(COUNTRY_NAMES_ZH, key=len, reverse=True):
        suffix = f", {country_en}"
        if affiliation.endswith(suffix):
            return affiliation[:-len(suffix)].strip(), country_en
    return affiliation, ""


def normalize_affiliation_pair(affiliation_en, affiliation_zh):
    """Return one clean Chinese affiliation in canonical institution-country order."""
    institution_en, country_en = split_structured_affiliation(affiliation_en)
    translated = clean_display_text(affiliation_zh)

    if country_en:
        country_zh = COUNTRY_NAMES_ZH[country_en]

        # The curated dictionary always wins over cached machine translations.
        curated = institution_name_zh(institution_en)
        if curated:
            return f"{curated}，{country_zh}"

        institution_zh = clean_chinese_institution(translated, country_zh)
        if not has_chinese(institution_zh):
            # Keep the source institution name instead of publishing a bad
            # machine translation or a country-only affiliation.
            institution_zh = institution_en

        return f"{institution_zh}，{country_zh}"

    curated = institution_name_zh(institution_en)
    if curated:
        return curated

    # Raw affiliation strings may not contain a structured country suffix.
    # Keep a usable Chinese translation, otherwise retain the original source.
    return translated if has_chinese(translated) else institution_en


def normalize_paper(paper):
    """Normalize every corresponding-author affiliation on one paper card."""
    affiliations_en = paper.get("corresponding_affiliations") or []
    affiliations_zh = paper.get("corresponding_affiliations_zh") or []

    normalized = []
    for index, affiliation_en in enumerate(affiliations_en):
        affiliation_zh = affiliations_zh[index] if index < len(affiliations_zh) else ""
        normalized.append(normalize_affiliation_pair(affiliation_en, affiliation_zh))

    updated = dict(paper)
    updated["corresponding_affiliations_zh"] = normalized
    return updated


def main():
    """Normalize the complete dataset and write the corrected JSON file."""
    payload = json.loads(PAPERS_FILE.read_text(encoding="utf-8"))
    papers = payload.get("papers") or []
    payload["papers"] = [normalize_paper(paper) for paper in papers]

    PAPERS_FILE.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Normalized Chinese affiliation display for {len(papers)} paper cards.")


if __name__ == "__main__":
    main()
