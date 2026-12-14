"""Exercise real Home Assistant action dispatch without sending NHS requests."""

import unittest
from datetime import date
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import homeassistant  # noqa: F401 -- Initialize Home Assistant's validation aliases first.
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)

from custom_components.blood_donor import service_helpers
from custom_components.blood_donor.api import (
    AuthenticationError,
    BookingResult,
    CannotConnect,
)
from custom_components.blood_donor.services import (
    async_setup_services,
    available_sessions,
    slot_summaries,
    venue_summaries,
)


class ActionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = TemporaryDirectory()
        self.hass = HomeAssistant(self.directory.name)
        self.entries = {}
        self.hass.config_entries = SimpleNamespace(
            async_entries=lambda domain: [
                entry for entry in self.entries.values() if entry.domain == domain
            ],
            async_get_entry=self.entries.get,
        )
        self.hass.auth = SimpleNamespace(
            async_get_user=AsyncMock(return_value=SimpleNamespace(is_admin=True))
        )
        self.first = self.add_account("first")
        self.notify = patch.object(
            service_helpers.persistent_notification, "async_create"
        ).start()
        self.addCleanup(patch.stopall)
        await async_setup_services(self.hass)

    async def asyncTearDown(self):
        await self.hass.async_block_till_done()
        if executor := getattr(self.hass, "import_executor", None):
            executor.shutdown(wait=True)
        self.directory.cleanup()

    def add_account(self, entry_id):
        api = SimpleNamespace(
            procedure_type="PLT",
            get_sessions=AsyncMock(return_value=[]),
            get_slots=AsyncMock(return_value=[]),
            get_venues=AsyncMock(return_value=[]),
            book_appointment=AsyncMock(
                return_value=BookingResult("confirmed", "confirmed")
            ),
        )
        coordinator = SimpleNamespace(
            api=api,
            data={},
            session_cache={},
            last_update_success=True,
            async_refresh=AsyncMock(),
        )
        entry = SimpleNamespace(
            entry_id=entry_id,
            domain="blood_donor",
            state=ConfigEntryState.LOADED,
            runtime_data=coordinator,
            async_start_reauth=Mock(),
        )
        self.entries[entry_id] = entry
        return entry

    async def call(self, action, data=None, **kwargs):
        return await self.hass.services.async_call(
            "blood_donor",
            action,
            data or {},
            blocking=True,
            return_response=kwargs.pop("return_response", True),
            **kwargs,
        )

    @staticmethod
    def booking_data():
        return {
            "session_id": "session",
            "session_date": "2027-01-06",
            "session_time": "12:55",
            "venue_id": "venue",
            "procedure_code": "PLT",
        }

    async def test_all_actions_remain_registered_without_accounts(self):
        self.entries.clear()
        await async_setup_services(self.hass)
        for name in (
            "refresh",
            "available_appointments",
            "session_slots",
            "book_appointment",
            "venue_search",
            "booking_helper",
        ):
            self.assertTrue(self.hass.services.has_service("blood_donor", name))
        with self.assertRaisesRegex(ServiceValidationError, "No Blood Donor"):
            await self.call("refresh")

    async def test_explicit_second_account_for_read_and_booking(self):
        second = self.add_account("second")
        await self.call(
            "available_appointments", {"config_entry_id": "second", "venue_id": "v"}
        )
        result = await self.call(
            "book_appointment", {**self.booking_data(), "config_entry_id": "second"}
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["config_entry_id"], "second")
        second.runtime_data.api.get_sessions.assert_awaited_once()
        second.runtime_data.api.book_appointment.assert_awaited_once_with(
            session_id="session",
            session_date="2027-01-06T00:00:00",
            session_time="T1255",
            venue_id="venue",
            procedure_code="PLT",
        )
        self.first.runtime_data.api.get_sessions.assert_not_awaited()
        self.first.runtime_data.api.book_appointment.assert_not_awaited()

    async def test_omitted_ambiguous_target_fails_before_network(self):
        second = self.add_account("second")
        with self.assertRaisesRegex(ServiceValidationError, "Select config_entry_id"):
            await self.call("book_appointment", self.booking_data())
        self.first.runtime_data.api.book_appointment.assert_not_awaited()
        second.runtime_data.api.book_appointment.assert_not_awaited()

    async def test_unloaded_removed_and_wrong_domain_never_fall_back(self):
        second = self.add_account("second")
        second.state = ConfigEntryState.NOT_LOADED
        with self.assertRaisesRegex(ServiceValidationError, "not loaded"):
            await self.call("refresh", {"config_entry_id": "second"})
        self.entries.pop("second")
        with self.assertRaisesRegex(ServiceValidationError, "does not exist"):
            await self.call("refresh", {"config_entry_id": "second"})
        self.entries["second"] = SimpleNamespace(domain="other")
        with self.assertRaisesRegex(ServiceValidationError, "does not exist"):
            await self.call("refresh", {"config_entry_id": "second"})
        self.first.runtime_data.async_refresh.assert_not_awaited()

    async def test_unambiguous_single_account_preserves_omitted_target(self):
        result = await self.call("refresh")
        self.assertEqual(result, {"config_entry_id": "first", "success": True})
        self.first.runtime_data.async_refresh.assert_awaited_once()

    async def test_user_permission_and_system_automation_context(self):
        for user in (None, SimpleNamespace(is_admin=False)):
            self.hass.auth.async_get_user.return_value = user
            with self.subTest(user=user), self.assertRaises(Unauthorized):
                await self.call(
                    "available_appointments",
                    {"venue_id": "v"},
                    context=Context(user_id="viewer"),
                )
        self.first.runtime_data.api.get_sessions.assert_not_awaited()
        self.hass.auth.async_get_user.return_value = SimpleNamespace(is_admin=True)
        await self.call("refresh", context=Context(user_id="admin"))
        # System/automation calls deliberately have no logged-in user.
        await self.call("refresh", context=Context())
        self.assertEqual(self.first.runtime_data.async_refresh.await_count, 2)

    async def test_session_cache_and_notifications_are_account_scoped(self):
        second = self.add_account("second")
        session = {
            "sessionId": "shared-id",
            "sessionDate": "2027-01-06T00:00:00",
            "periods": [{"availableSlots": 2}],
        }
        for entry in (self.first, second):
            entry.runtime_data.api.get_sessions.return_value = [session]
            entry.runtime_data.api.get_slots.return_value = [
                {"time": "T1255", "procedureCode": "PLT"}
            ]
            await self.call(
                "available_appointments",
                {
                    "config_entry_id": entry.entry_id,
                    "venue_id": "venue-" + entry.entry_id,
                },
            )
        result = await self.call(
            "session_slots",
            {
                "config_entry_id": "second",
                "session_id": "shared-id",
                "session_date": "2027-01-06",
            },
        )
        self.assertEqual(result["venue_id"], "venue-second")
        self.assertEqual(
            self.first.runtime_data.session_cache["shared-id"]["venue_id"],
            "venue-first",
        )
        ids = [call.kwargs["notification_id"] for call in self.notify.call_args_list]
        self.assertIn("blood_donor_first_available_appointments", ids)
        self.assertIn("blood_donor_second_available_appointments", ids)
        self.assertIn("blood_donor_second_session_slots", ids)
        self.assertIn('config_entry_id: "second"', self.notify.call_args.args[1])

    async def test_unknown_or_different_date_cache_never_invents_a_venue(self):
        self.first.runtime_data.session_cache["session"] = {
            "session_date": "2027-01-05T00:00:00",
            "venue_id": "wrong-venue",
        }
        self.first.runtime_data.api.get_slots.return_value = [{"time": "T1255"}]
        response = await self.call(
            "session_slots", {"session_id": "session", "session_date": "2027-01-06"}
        )
        self.assertIsNone(response["venue_id"])
        self.assertNotIn("TB78A", self.notify.call_args.args[1])
        self.assertNotIn("wrong-venue", self.notify.call_args.args[1])

    async def test_optional_response_metadata_matches_real_calls(self):
        calls = (
            ("refresh", {}),
            ("available_appointments", {"venue_id": "v"}),
            ("session_slots", {"session_id": "s", "session_date": "2027-01-06"}),
            ("venue_search", {"search_criteria": "Example"}),
            ("book_appointment", self.booking_data()),
        )
        for action, data in calls:
            with self.subTest(action=action):
                self.assertIsInstance(await self.call(action, data), dict)
                self.assertIsNone(await self.call(action, data, return_response=False))

    async def test_action_validation_rejects_unknown_fields_and_invalid_times(self):
        for data in (
            {**self.booking_data(), "session_time": "24:00"},
            {**self.booking_data(), "session_time": "12:55:01"},
            {**self.booking_data(), "session_date": "2027-02-31"},
            {**self.booking_data(), "venue_id": ""},
            {**self.booking_data(), "unexpected": "field"},
        ):
            with self.subTest(data=data), self.assertRaises(vol.Invalid):
                await self.call("book_appointment", data)
        self.first.runtime_data.api.book_appointment.assert_not_awaited()

    async def test_search_bounds_fail_before_network(self):
        with self.assertRaises(ServiceValidationError):
            await self.call(
                "available_appointments",
                {"venue_id": "v", "start_date": "2027-01-06", "end_date": "2027-01-05"},
            )
        with self.assertRaises(ServiceValidationError):
            await self.call(
                "available_appointments",
                {"venue_id": "v", "start_date": "2027-01-06", "end_date": "2028-01-08"},
            )
        for distance in (float("nan"), float("inf"), -1):
            with self.assertRaises(vol.Invalid):
                await self.call(
                    "venue_search",
                    {"search_criteria": "Example", "max_distance": distance},
                )
        self.first.runtime_data.api.get_sessions.assert_not_awaited()
        self.first.runtime_data.api.get_venues.assert_not_awaited()

    async def test_api_failure_is_visible_and_auth_starts_reauthentication(self):
        self.first.runtime_data.api.get_sessions.side_effect = CannotConnect()
        with self.assertRaisesRegex(HomeAssistantError, "could not be reached"):
            await self.call("available_appointments", {"venue_id": "v"})
        self.first.runtime_data.api.get_sessions.side_effect = AuthenticationError()
        with self.assertRaisesRegex(HomeAssistantError, "Reauthenticate"):
            await self.call("available_appointments", {"venue_id": "v"})
        self.first.async_start_reauth.assert_called_once_with(self.hass)

    async def test_unexpected_error_text_cannot_reach_logs_or_notifications(self):
        secret = "PRIVATE_RESPONSE_TOKEN_EMAIL_DONOR"
        self.first.runtime_data.api.get_venues.side_effect = RuntimeError(secret)
        with self.assertLogs(service_helpers.__name__, level="ERROR") as captured:
            with self.assertRaises(HomeAssistantError) as raised:
                await self.call("venue_search", {"search_criteria": "Example"})
        self.assertNotIn(secret, str(raised.exception))
        self.assertNotIn(secret, "\n".join(captured.output))
        self.notify.assert_not_called()

    async def test_booking_three_outcomes_and_unconsumed_failure(self):
        secret = "PRIVATE_RAW_BOOKING_BODY"
        for status in ("confirmed", "rejected", "unknown"):
            with self.subTest(status=status):
                self.first.runtime_data.api.book_appointment.return_value = (
                    BookingResult(status, secret, {"token": secret})
                )
                result = await self.call("book_appointment", self.booking_data())
                self.assertEqual(result["status"], status)
                self.assertEqual(result["success"], status == "confirmed")
                self.assertEqual(
                    "booked successfully" in result["message"], status == "confirmed"
                )
                self.assertNotIn(secret, str(result))
                self.assertNotIn(secret, self.notify.call_args.args[1])
        with self.assertRaisesRegex(HomeAssistantError, "outcome is unknown"):
            await self.call(
                "book_appointment", self.booking_data(), return_response=False
            )

    async def test_confirmed_booking_stays_confirmed_when_entity_refresh_fails(self):
        self.first.runtime_data.async_refresh.side_effect = RuntimeError(
            "PRIVATE_REFRESH_BODY"
        )
        result = await self.call("book_appointment", self.booking_data())
        self.assertTrue(result["success"])
        self.assertEqual(result["status"], "confirmed")
        self.assertIn("booked successfully", result["message"])
        self.assertIn("could not yet be refreshed", result["message"])
        self.assertNotIn("PRIVATE_REFRESH_BODY", str(result))

    async def test_refresh_failure_does_not_report_success(self):
        self.first.runtime_data.last_update_success = False
        with self.assertRaisesRegex(HomeAssistantError, "unavailable after refresh"):
            await self.call("refresh")


class ResponseNormalizationTests(unittest.TestCase):
    def test_invalid_public_search_rows_are_skipped(self):
        self.assertEqual(
            available_sessions(
                [
                    {"sessionId": "bad-date", "sessionDate": None},
                    {
                        "sessionId": "valid",
                        "sessionDate": "2027-01-06",
                        "periods": [
                            {"availableSlots": "no"},
                            {
                                "availableSlots": 2,
                                "startTime": "0900",
                                "endTime": "1200",
                            },
                        ],
                    },
                ]
            ),
            [
                {
                    "session_id": "valid",
                    "session_date": "2027-01-06T00:00:00",
                    "date": "2027-01-06",
                    "total_available": 2,
                    "periods": [
                        {
                            "start_time": "09:00",
                            "end_time": "12:00",
                            "available_slots": 2,
                        }
                    ],
                }
            ],
        )
        self.assertEqual(slot_summaries([{"time": None}, {"time": "24:00"}]), [])
        self.assertEqual(
            venue_summaries([{"venue": {"venueId": "v"}, "venueDistance": None}], 20),
            [],
        )

    def test_action_input_dates_and_times_are_canonical(self):
        self.assertEqual(
            service_helpers.provider_date(date(2027, 1, 6)), "2027-01-06T00:00:00"
        )
        self.assertEqual(service_helpers.provider_time("12:55:00"), "T1255")
        with self.assertRaises(vol.Invalid):
            service_helpers.provider_date("2027-01-06T12:00:00")
