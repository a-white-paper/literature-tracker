"""Unit tests for the optional AI paper-analysis pipeline."""

import unittest
import io
import json
from unittest.mock import patch

from enrich_ai import extract_output_text, source_fingerprint, validate_analysis, request_local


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

    def test_loopback_generation(self):
        """Check local inference sends only public fields without authorization headers."""
        note = {"summary_zh": "摘要", "novelty_points": ["贡献"], "significance_zh": "意义",
                "caveats_zh": ["限制"]}
        choice = {"finish_reason": "stop", "message": {"content": json.dumps(note)}}
        payload = io.BytesIO(json.dumps({"choices": [choice]}).encode())
        with patch("enrich_ai.urlopen", return_value=payload) as send:
            self.assertEqual(request_local({"title": "Test", "notes": "private"}), note)
        request = send.call_args.args[0]
        self.assertTrue(request.full_url.startswith("http://127.0.0.1:18089/"))
        self.assertNotIn("Authorization", request.headers)
        self.assertNotIn(b"private", request.data)
        for value in ("English only", "摘要 <script>", "解读 https://example.org"):
            with self.assertRaises(ValueError):
                validate_analysis(dict(note, summary_zh=value))


if __name__ == "__main__":
    unittest.main()
