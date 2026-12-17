"""Source-level regression checks for supported Home Assistant versions."""

import ast
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "blood_donor"


def _exception_keys(node):
    """Collect literal keys on HA exceptions and the API errors they wrap."""
    match node:
        case ast.Assign(
            targets=[ast.Name(id="translation_key")], value=ast.Constant(value=key)
        ):
            yield key
        case ast.Raise(exc=ast.Call(keywords=keywords)):
            for arg in keywords:
                if arg.arg != "translation_key":
                    continue
                match arg.value:
                    case ast.Constant(value=key):
                        yield key
                    case ast.IfExp(
                        body=ast.Constant(value=yes), orelse=ast.Constant(value=no)
                    ):
                        yield yes
                        yield no


class SourceCompatibilityTests(unittest.TestCase):
    def test_action_schemas_use_home_assistant_validation(self):
        from custom_components.blood_donor.compat import vol
        from custom_components.blood_donor.services import (
            SERVICE_SCHEMA_AVAILABLE_APPOINTMENTS,
        )

        # HA date validation failures must use the same exception as the schema.
        with self.assertRaises(vol.Invalid):
            SERVICE_SCHEMA_AVAILABLE_APPOINTMENTS(
                {"venue_id": "test", "start_date": "bad-date"}
            )

    def test_booking_blueprint_schema(self):
        from homeassistant.components.automation.config import (
            AUTOMATION_BLUEPRINT_SCHEMA,
        )
        from homeassistant.components.blueprint.models import Blueprint
        from homeassistant.util.yaml import load_yaml_dict

        path = ROOT.parents[1] / "blueprints/automation/blood_donor.yaml"
        blueprint = Blueprint(
            load_yaml_dict(path),
            expected_domain="automation",
            schema=AUTOMATION_BLUEPRINT_SCHEMA,
        )
        self.assertFalse(blueprint.inputs["book"]["default"])
        self.assertFalse(blueprint.inputs["manual_book"]["default"])
        self.assertEqual(blueprint.inputs["calendars"]["default"], [])

    def test_translation_resources_and_icons_match(self):
        strings = json.loads((ROOT / "strings.json").read_text(encoding="utf-8"))
        self.assertEqual(
            strings,
            json.loads((ROOT / "translations/en.json").read_text(encoding="utf-8")),
        )
        icons = json.loads((ROOT / "icons.json").read_text(encoding="utf-8"))["entity"]
        self.assertEqual(strings["entity"].keys(), icons.keys())
        for platform, entities in strings["entity"].items():
            self.assertEqual(entities.keys(), icons[platform].keys())
            for key, fields in entities.items():
                with self.subTest(platform=platform, key=key):
                    self.assertTrue(fields["name"].strip())
                    self.assertRegex(
                        icons[platform][key]["default"], r"^mdi:[a-z0-9-]+$"
                    )

    def test_exception_translation_keys(self):
        strings = json.loads((ROOT / "strings.json").read_text(encoding="utf-8"))
        keys = set()
        for path in ROOT.glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                keys.update(_exception_keys(node))
        self.assertEqual(keys, strings["exceptions"].keys())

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
