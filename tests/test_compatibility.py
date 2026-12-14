"""Source-level regression checks for supported Home Assistant versions."""

import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "blood_donor"


class SourceCompatibilityTests(unittest.TestCase):
    def test_no_legacy_connection_classes_or_timeout_dependency(self):
        for path in ROOT.glob("*.py"):
            with self.subTest(path=path.name):
                source = path.read_text(encoding="utf-8")
                self.assertNotIn("CONN_CLASS_", source)
                self.assertNotIn("CONNECTION_CLASS", source)
                self.assertNotIn("import async_timeout", source)

    def test_manifest_keeps_cloud_polling_and_no_unused_dependencies(self):
        manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["config_flow"])
        self.assertEqual(manifest["iot_class"], "cloud_polling")
        self.assertIn("persistent_notification", manifest["dependencies"])
        self.assertEqual(manifest["requirements"], [])

    def test_notifications_use_explicit_hass(self):
        calls = []
        for path in ROOT.glob("*.py"):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("hass.components", source)
            calls.extend(
                node
                for node in ast.walk(ast.parse(source))
                if isinstance(node, ast.Call)
                and ast.unparse(node.func) == "persistent_notification.async_create"
            )
        self.assertTrue(calls)
        for call in calls:
            self.assertTrue(call.args)
            self.assertEqual(ast.unparse(call.args[0]), "hass")
