"""Compatibility regressions for Blood Donor (no live NHS requests)."""

import ast
import importlib
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "blood_donor"


class SourceCompatibilityTests(unittest.TestCase):
    def test_no_legacy_connection_classes(self):
        for path in ROOT.glob("*.py"):
            with self.subTest(path=path.name):
                source = path.read_text(encoding="utf-8")
                self.assertNotIn("CONN_CLASS_", source)
                self.assertNotIn("CONNECTION_CLASS", source)

    def test_manifest_keeps_cloud_polling(self):
        manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["config_flow"])
        self.assertEqual(manifest["iot_class"], "cloud_polling")
        self.assertIn("persistent_notification", manifest["dependencies"])

    def test_notifications_use_explicit_hass(self):
        for filename in ("booking_helper.py", "services.py"):
            with self.subTest(path=filename):
                source = (ROOT / filename).read_text(encoding="utf-8")
                self.assertNotIn("hass.components", source)
                calls = [
                    node
                    for node in ast.walk(ast.parse(source))
                    if isinstance(node, ast.Call)
                    and ast.unparse(node.func) == "persistent_notification.async_create"
                ]
                self.assertTrue(calls)
                for call in calls:
                    self.assertTrue(call.args, f"{filename}:{call.lineno}")
                    self.assertEqual(ast.unparse(call.args[0]), "hass")


class ConfigFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Use the actual Home Assistant ConfigFlow class. Mock only the API,
        # the session factory and result helpers; no credentials leave the test.
        self.module = importlib.import_module(
            "custom_components.blood_donor.config_flow"
        )
        self.flow = self.module.BloodDonorConfigFlow()
        self.flow.hass = Mock()
        self.flow.async_show_form = Mock()
        self.flow.async_create_entry = Mock()
        self.credentials = {"username": "test-user", "password": "test-password"}
        self.session = Mock()
        self.api = Mock(login=AsyncMock())
        self.addCleanup(
            patch.stopall
        )
        self.session_factory = patch.object(
            self.module, "async_get_clientsession", return_value=self.session
        ).start()
        self.api_factory = patch.object(
            self.module, "BloodDonorApi", return_value=self.api
        ).start()

    async def test_initial_form(self):
        self.assertEqual(self.flow.VERSION, 1)
        result = await self.flow.async_step_user()
        self.flow.async_show_form.assert_called_once_with(
            step_id="user", data_schema=self.module.DATA_SCHEMA, errors={}
        )
        self.assertIs(result, self.flow.async_show_form.return_value)
        self.api_factory.assert_not_called()

    async def test_successful_login_preserves_entry_data(self):
        self.api.login.return_value = True
        result = await self.flow.async_step_user(self.credentials)
        self.session_factory.assert_called_once_with(self.flow.hass)
        self.api_factory.assert_called_once_with(
            self.session, self.credentials["username"], self.credentials["password"]
        )
        self.api.login.assert_awaited_once()
        self.flow.async_create_entry.assert_called_once_with(
            title=self.credentials["username"], data=self.credentials
        )
        self.assertIs(result, self.flow.async_create_entry.return_value)

    async def test_invalid_auth(self):
        self.api.login.return_value = False
        await self.flow.async_step_user(self.credentials)
        self.flow.async_show_form.assert_called_once_with(
            step_id="user",
            data_schema=self.module.DATA_SCHEMA,
            errors={"base": "invalid_auth"},
        )
        self.flow.async_create_entry.assert_not_called()

    async def test_unexpected_login_exception(self):
        self.api.login.side_effect = RuntimeError("Test error")
        with self.assertLogs(self.module.__name__, level="ERROR"):
            await self.flow.async_step_user(self.credentials)
        self.flow.async_show_form.assert_called_once_with(
            step_id="user",
            data_schema=self.module.DATA_SCHEMA,
            errors={"base": "unknown"},
        )
        self.flow.async_create_entry.assert_not_called()


class BookingNotificationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.module = importlib.import_module(
            "custom_components.blood_donor.booking_helper"
        )
        # No hass.components attribute: reproduce the modern HA interface.
        self.hass = SimpleNamespace(services=Mock(), data={})
        self.hass.services.has_service.return_value = False
        await self.module.setup_booking_helper_service(self.hass)
        self.handler = self.hass.services.async_register.call_args.args[2]

    async def test_invalid_parameters_notification(self):
        call = SimpleNamespace(data={"venue_id": "test", "target_day_of_week": "bad"})
        with patch.object(self.module.persistent_notification, "async_create") as notify:
            result = await self.handler(call)
        self.assertFalse(result["success"])
        self.assertIn("Invalid booking helper parameters", result["error"])
        notify.assert_called_once_with(
            self.hass,
            result["error"],
            title="Blood Donor Booking Helper Error",
            notification_id="blood_donor_booking_helper_invalid_params",
        )

    async def test_missing_date_notification(self):
        call = SimpleNamespace(data={"venue_id": "test"})
        with patch.object(self.module.persistent_notification, "async_create") as notify:
            result = await self.handler(call)
        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "Either target_date or target_day_of_week must be provided")
        notify.assert_called_once_with(
            self.hass,
            result["error"],
            title="Blood Donor Booking Helper Error",
            notification_id="blood_donor_booking_helper_missing_date",
        )
