"""Regression tests for the exact-version dependency-advisory triage."""

import unittest
from unittest.mock import patch

from scripts.audit_dependencies import replacement_active, review_report


def report(name="orjson", version="3.13.0", advisory="PYSEC-2026-4403"):
    return {"dependencies": [{"name": name, "version": version, "vulns": [{"id": advisory}]}]}


class DependencyAuditTests(unittest.TestCase):
    def test_known_metadata_finding_requires_verified_runtime(self):
        mitigated, outstanding = review_report(report(), patched_runtime=True)
        self.assertEqual(len(mitigated), 1)
        self.assertFalse(outstanding)
        mitigated, outstanding = review_report(report(), patched_runtime=False)
        self.assertFalse(mitigated)
        self.assertEqual(len(outstanding), 1)

    def test_different_version_package_or_advisory_is_not_exempt(self):
        for data in (
            report(version="3.13.1"),
            report(name="another-package"),
            report(advisory="PYSEC-2026-9999"),
        ):
            with self.subTest(data=data):
                mitigated, outstanding = review_report(data, patched_runtime=True)
                self.assertFalse(mitigated)
                self.assertEqual(len(outstanding), 1)

    def test_skipped_or_empty_scan_is_not_clean(self):
        _, outstanding = review_report(
            {"dependencies": [{"name": "example", "skip_reason": "unavailable"}]},
            patched_runtime=True,
        )
        self.assertEqual(len(outstanding), 1)
        with self.assertRaises(ValueError):
            review_report({"dependencies": []}, patched_runtime=True)

    def test_runtime_replacement_must_match_modules_and_reviewed_versions(self):
        with (
            patch("scripts.audit_dependencies.version", side_effect=["2026.12.2", "3.13.0"]),
            patch("scripts.audit_dependencies.import_module", return_value=object()),
        ):
            self.assertTrue(replacement_active())
        with (
            patch("scripts.audit_dependencies.version", side_effect=["2026.12.2", "3.13.0"]),
            patch("scripts.audit_dependencies.import_module", side_effect=[object(), object()]),
        ):
            self.assertFalse(replacement_active())
        with patch("scripts.audit_dependencies.version", return_value="2026.12.3"):
            self.assertFalse(replacement_active())
