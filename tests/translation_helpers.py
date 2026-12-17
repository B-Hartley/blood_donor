"""Verify translated failures in portable tests without a running HA frontend."""

import json
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "blood_donor"
ENGLISH = json.loads((ROOT / "translations/en.json").read_text(encoding="utf-8"))


@contextmanager
def translated_error(case, error_type, expected_text):
    """Check the actual translation metadata and English message."""
    with case.assertRaises(error_type) as caught:
        yield caught
    error = caught.exception
    case.assertEqual(error.translation_domain, "blood_donor")
    case.assertIsNone(error.translation_placeholders)
    case.assertIn(
        expected_text, ENGLISH["exceptions"][error.translation_key]["message"]
    )
