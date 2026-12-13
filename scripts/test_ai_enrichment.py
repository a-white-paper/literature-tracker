"""Unit tests for the optional AI paper-analysis pipeline."""

import unittest

from enrich_ai import extract_output_text, source_fingerprint, validate_analysis


class AIEnrichmentTests(unittest.TestCase):
    """Check response parsing and reject incomplete AI-generated records."""

    def test_extract_output_text_from_responses_payload(self):
        payload = {
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": '{"summary_zh":"摘要"}'}],
            }]
        }
        self.assertEqual(extract_output_text(payload), '{"summary_zh":"摘要"}')

    def test_validate_complete_analysis(self):
        validate_analysis({
            "summary_zh": "中文摘要",
            "novelty_points": ["贡献点一", "贡献点二"],
            "significance_zh": "研究意义",
            "caveats_zh": ["需要阅读全文核实"],
        })

    def test_reject_missing_analysis_fields(self):
        with self.assertRaises(ValueError):
            validate_analysis({"summary_zh": "只有摘要"})

    def test_source_fingerprint_changes_with_abstract(self):
        first = {"title": "Paper title", "abstract": "First abstract"}
        second = {"title": "Paper title", "abstract": "Second abstract"}
        self.assertNotEqual(source_fingerprint(first), source_fingerprint(second))


if __name__ == "__main__":
    unittest.main()
