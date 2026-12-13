"""Regression tests for optional archive-entry dates on literature records."""

import unittest
from datetime import date

from validate_papers import validate_papers


class ArchiveEntryDateTests(unittest.TestCase):
    """Check new intake-date validation while keeping legacy records valid."""

    def test_legacy_record_without_added_at_remains_valid(self):
        papers = [{
            "title": "Photocatalytic organic synthesis",
            "date": "2026-12-01",
            "doi": "10.1021/example.1",
            "corresponding_affiliations": [],
            "corresponding_affiliations_zh": [],
        }]
        errors, _ = validate_papers(papers, today=date(2026, 12, 13))
        self.assertEqual(errors, [])

    def test_valid_added_at_is_accepted(self):
        papers = [{
            "title": "Photocatalytic organic synthesis",
            "date": "2026-12-01",
            "added_at": "2026-12-13",
            "doi": "10.1021/example.2",
            "corresponding_affiliations": [],
            "corresponding_affiliations_zh": [],
        }]
        errors, _ = validate_papers(papers, today=date(2026, 12, 13))
        self.assertEqual(errors, [])

    def test_invalid_added_at_is_rejected(self):
        papers = [{
            "title": "Photocatalytic organic synthesis",
            "date": "2026-12-01",
            "added_at": "13-12-2026",
            "doi": "10.1021/example.3",
            "corresponding_affiliations": [],
            "corresponding_affiliations_zh": [],
        }]
        errors, _ = validate_papers(papers, today=date(2026, 12, 13))
        self.assertTrue(any("archive entry date" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
