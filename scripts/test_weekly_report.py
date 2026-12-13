"""Tests for automatic weekly literature report generation."""

import unittest
from datetime import date

from generate_weekly_report import build_report, week_range


class WeeklyReportTests(unittest.TestCase):
    """Verify date boundaries and evidence-aware report content."""

    def test_week_range_is_monday_to_sunday(self):
        start, end = week_range(date(2026, 12, 13))
        self.assertEqual(start, date(2026, 12, 7))
        self.assertEqual(end, date(2026, 12, 13))

    def test_report_includes_only_papers_in_current_week(self):
        papers = [
            {"title": "Current paper", "date": "2026-12-10", "tags": ["Photocatalysis"]},
            {"title": "Previous paper", "date": "2026-12-06", "tags": ["Electrochemistry"]},
        ]
        report = build_report(papers, {}, date(2026, 12, 13))
        self.assertIn("Current paper", report)
        self.assertNotIn("Previous paper", report)
        self.assertIn("Photocatalysis: 1", report)

    def test_report_includes_optional_ai_notes_with_caveat(self):
        papers = [{
            "title": "AI-assisted paper",
            "date": "2026-12-10",
            "doi": "10.1021/example.1",
            "tags": ["Organic synthesis"],
        }]
        ai = {
            "10.1021/example.1": {
                "summary_zh": "基于摘要生成的中文概述。",
                "novelty_points": ["摘要中报告的方法学贡献。"],
                "significance_zh": "可能拓展相关反应设计。",
            }
        }
        report = build_report(papers, ai, date(2026, 12, 13))
        self.assertIn("基于摘要生成的中文概述", report)
        self.assertIn("not claims of priority", report)


if __name__ == "__main__":
    unittest.main()
