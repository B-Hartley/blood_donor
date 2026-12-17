"""Planner regressions, including real Home Assistant schema/consent dispatch."""

import asyncio
import unittest
from copy import deepcopy
from datetime import UTC, date, datetime
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import homeassistant  # noqa: F401 -- Initialize Home Assistant's validation aliases first.
import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.blood_donor import booking_helper as helper
from custom_components.blood_donor import service_helpers
from custom_components.blood_donor.api import BloodDonorApi, BookingResult
from custom_components.blood_donor.services import async_setup_services
from custom_components.blood_donor.utils import normalize_account_data
from tests.http_fixtures import Response
from tests.translation_helpers import translated_error

NOW = datetime(2026, 12, 14, 9, tzinfo=UTC)
COMPLETED = {
    "status": "completed",
    "session": {"sessionDate": "2026-11-20T00:00:00"},
    "time": "T1255",
}
DATA = {
    "appointments_available": True,
    "appointments": [COMPLETED],
    "eligibility": {"nextPossibleAppointmentDate": "2026-12-15T00:00:00"},
}


def scheduled(day, **fields):
    return {"session": {"sessionDate": day}, "time": "T1255", "status": "B", **fields}


class PlannerActionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = TemporaryDirectory()
        self.hass = HomeAssistant(self.directory.name)

        async def sessions(venue, start, end, procedure):
            return [
                {
                    "sessionId": "session",
                    "sessionDate": start,
                    "periods": [{"availableSlots": 2}],
                }
            ]

        self.api = SimpleNamespace(
            procedure_type="PLT",
            get_sessions=AsyncMock(side_effect=sessions),
            get_slots=AsyncMock(
                return_value=[
                    {
                        "time": "T1255",
                        "procedureCode": "PLT",
                        "procedureDescription": "Platelet",
                    }
                ]
            ),
            book_appointment=AsyncMock(
                return_value=BookingResult("confirmed", "confirmed")
            ),
        )
        self.coordinator = SimpleNamespace(
            api=self.api,
            data=deepcopy(DATA),
            last_update_success=True,
            async_refresh=AsyncMock(),
            session_cache={},
        )
        self.entry = SimpleNamespace(
            entry_id="account",
            domain="blood_donor",
            state=ConfigEntryState.LOADED,
            runtime_data=self.coordinator,
            async_start_reauth=Mock(),
        )
        self.hass.config_entries = SimpleNamespace(
            async_entries=lambda domain: [self.entry],
            async_get_entry=lambda entry_id: (
                self.entry if entry_id == "account" else None
            ),
        )
        self.notify = patch.object(
            service_helpers.persistent_notification, "async_create"
        ).start()
        patch.object(helper.dt_util, "utcnow", return_value=NOW).start()
        self.addCleanup(patch.stopall)
        await async_setup_services(self.hass)

    async def asyncTearDown(self):
        await self.hass.async_block_till_done()
        if executor := getattr(self.hass, "import_executor", None):
            executor.shutdown(wait=True)
        self.directory.cleanup()

    async def call(self, **data):
        return await self.hass.services.async_call(
            "blood_donor",
            "booking_helper",
            {"venue_id": "venue", "target_date": "2026-12-16", **data},
            blocking=True,
            return_response=True,
        )

    async def test_false_boolean_forms_and_default_never_book(self):
        for value in (False, "false", "off", "0", 0):
            with self.subTest(auto_book=value):
                response = await self.call(auto_book=value)
                self.assertEqual(response["status"], "preview")
                self.assertTrue(response["success"])
                self.assertNotIn("booked successfully", response["message"])
        response = await self.call()
        self.assertEqual(response["appointment"]["date"], "2026-12-16")
        self.api.book_appointment.assert_not_awaited()

    async def test_true_is_explicit_and_booking_uses_the_shared_api(self):
        response = await self.call(auto_book=True)
        self.assertEqual(response["status"], "confirmed")
        self.assertIn("booked successfully", response["message"])
        self.api.book_appointment.assert_awaited_once_with(
            session_id="session",
            session_date="2026-12-16T00:00:00",
            session_time="T1255",
            venue_id="venue",
            procedure_code="PLT",
            min_days_from_last_appointment=14,
        )
        self.assertEqual(self.coordinator.async_refresh.await_count, 2)

    async def test_invalid_consent_and_parameters_fail_before_any_network(self):
        cases = [
            {"target_day_of_week": "not-a-weekday"},
            {"auto_book": "flase"},
            {"auto_book": 2},
            {"auto_book": float("nan")},
            {"auto_book": None},
            {"auto_book": {}},
            {"target_time": "24:00"},
            {"target_time": "12:99"},
            {"target_time": "12:55:01"},
            {"target_time": "12345"},
            {"tolerance_hours": -1},
            {"tolerance_hours": float("inf")},
            {"tolerance_hours": float("nan")},
            {"tolerance_hours": 13},
            {"min_days_from_last_appointment": -1},
            {"min_days_from_last_appointment": 1.5},
            {"min_days_from_last_appointment": float("inf")},
            {"min_days_from_last_appointment": 366},
            {"target_date": "2027-02-31"},
            {"unknown_field": True},
            {"target_day_of_week": "wednesday"},
        ]
        for data in cases:
            with self.subTest(data=data), self.assertRaises(vol.Invalid):
                await self.call(**data)
        with self.assertRaises(vol.Invalid):
            await self.hass.services.async_call(
                "blood_donor",
                "booking_helper",
                {"venue_id": "v"},
                blocking=True,
                return_response=True,
            )
        self.coordinator.async_refresh.assert_not_awaited()
        self.api.get_sessions.assert_not_awaited()
        self.api.book_appointment.assert_not_awaited()

    async def test_explicit_date_is_not_overwritten_by_weekday_calculation(self):
        response = await self.call(target_date="2026-12-18")
        self.assertEqual(response["appointment"]["date"], "2026-12-18")
        self.api.get_sessions.assert_awaited_once_with(
            "venue",
            "2026-12-18T00:00:00",
            "2026-12-18T00:00:00",
            "PLT",
        )

    async def test_weekday_uses_provider_bound_and_personal_spacing(self):
        self.coordinator.data["eligibility"]["nextPossibleAppointmentDate"] = (
            "2026-12-17"
        )
        response = await self.hass.services.async_call(
            "blood_donor",
            "booking_helper",
            {"venue_id": "venue", "target_day_of_week": "wednesday"},
            blocking=True,
            return_response=True,
        )
        self.assertEqual(response["appointment"]["date"], "2026-12-23")
        self.assertEqual(response["provider_earliest_date"], "2026-12-17")

    async def test_unrepresentable_weekday_does_not_start_a_search(self):
        self.coordinator.data["eligibility"]["nextPossibleAppointmentDate"] = (
            "9999-12-31"
        )
        with translated_error(self, ServiceValidationError, "out of range"):
            await self.hass.services.async_call(
                "blood_donor",
                "booking_helper",
                {"venue_id": "venue", "target_day_of_week": "monday"},
                blocking=True,
            )
        self.api.get_sessions.assert_not_awaited()

    async def test_explicit_date_before_eligibility_is_rejected_without_search(self):
        self.coordinator.data["eligibility"]["nextPossibleAppointmentDate"] = (
            "2026-12-17"
        )
        with translated_error(self, ServiceValidationError, "before the provider"):
            await self.call(auto_book=True, min_days_from_last_appointment=0)
        self.api.get_sessions.assert_not_awaited()
        self.api.book_appointment.assert_not_awaited()

    async def test_future_only_account_uses_latest_booking_for_spacing(self):
        self.coordinator.data = normalize_account_data(
            {
                "appointments": [scheduled("2027-01-06"), scheduled("2026-12-23")],
                "eligibility": {"nextPossibleAppointmentDate": "2027-01-20"},
            }
        )
        for auto in (False, True):
            result = await self.hass.services.async_call(
                "blood_donor",
                "booking_helper",
                {
                    "venue_id": "venue",
                    "target_day_of_week": "wednesday",
                    "auto_book": auto,
                },
                blocking=True,
                return_response=True,
            )
            self.assertEqual(result["appointment"]["date"], "2027-01-20")
            self.assertIsNone(result["last_donation_date"])
            self.assertEqual(result["spacing_from_date"], "2027-01-06")
            self.assertEqual(result["warnings"], [])
            self.assertEqual(self.api.book_appointment.await_count, int(auto))

    async def test_limit_stops_before_search_and_checks_count(self):
        for limit in (0, True, 1.5, 21):
            with self.assertRaises(vol.Invalid):
                await self.call(max_upcoming=limit)
        for data in (
            {"appointments_available": False},
            {"appointments": [scheduled("2027-03-01")]},
        ):
            self.coordinator.data = {**DATA, **data}
            response = await self.call(max_upcoming=1, auto_book=True)
            self.assertEqual(response["status"], "limit_reached")
        self.api.get_sessions.assert_not_awaited()
        self.api.book_appointment.assert_not_awaited()

    async def test_limit_passed_to_final_preflight_and_calendar_start_has_offset(self):
        result = await self.call(
            auto_book=True, max_upcoming=2, target_date="2027-07-07"
        )
        self.assertEqual(result["appointment"]["start"], "2027-07-07T12:55:00+01:00")
        self.assertEqual(self.api.book_appointment.await_args.kwargs["max_upcoming"], 2)

    async def test_unknown_history_allows_warning_preview_and_blocks_auto_book(self):
        self.coordinator.data["appointments"] = []
        response = await self.call()
        self.assertEqual(response["status"], "preview")
        self.assertIsNone(response["last_donation_date"])
        self.assertIn("history is unknown", " ".join(response["warnings"]))
        with translated_error(self, ServiceValidationError, "history is unknown"):
            await self.call(auto_book=True)
        self.api.book_appointment.assert_not_awaited()

    async def test_disabling_personal_spacing_does_not_disable_provider_bound(self):
        self.coordinator.data["appointments"] = []
        response = await self.call(auto_book=True, min_days_from_last_appointment=0)
        self.assertTrue(response["success"])
        self.assertIsNone(response["last_donation_date"])
        self.api.book_appointment.assert_awaited_once()
        self.coordinator.data["eligibility"] = {}
        with translated_error(self, ServiceValidationError, "eligibility is unknown"):
            await self.call(auto_book=True, min_days_from_last_appointment=0)
        self.api.book_appointment.assert_awaited_once()

    async def test_failed_refresh_cannot_use_stale_planning_data(self):
        self.coordinator.last_update_success = False
        with translated_error(self, HomeAssistantError, "unavailable after refresh"):
            await self.call(auto_book=True)
        self.coordinator.async_refresh.assert_awaited_once()
        self.api.get_sessions.assert_not_awaited()
        self.api.book_appointment.assert_not_awaited()

    async def test_refresh_exception_has_no_raw_error_output(self):
        self.coordinator.async_refresh.side_effect = RuntimeError("PRIVATE_BODY_SECRET")
        with self.assertRaises(HomeAssistantError) as raised:
            await self.call(auto_book=True)
        self.assertNotIn("PRIVATE_BODY_SECRET", str(raised.exception))
        self.notify.assert_not_called()

    async def test_unknown_booking_result_is_not_treated_as_ordinary_failure(self):
        self.api.book_appointment.return_value = BookingResult(
            "unknown", "PRIVATE_BODY_SECRET"
        )
        response = await self.call(auto_book=True)
        self.assertEqual(response["status"], "unknown")
        self.assertFalse(response["success"])
        self.assertNotIn("booked successfully", response["message"])
        self.assertIn("Check your account", response["message"])
        self.assertNotIn("try again later", response["message"].lower())
        self.assertNotIn("PRIVATE_BODY_SECRET", str(response))
        self.assertEqual(self.coordinator.async_refresh.await_count, 1)

    async def test_no_matching_slot_is_an_explicit_search_result(self):
        self.api.get_slots.return_value = [{"time": None}, {"time": "T2300"}]
        response = await self.call(auto_book=True)
        self.assertEqual(response["status"], "no_match")
        self.assertFalse(response["success"])
        self.assertIsNone(response["appointment"])
        self.api.book_appointment.assert_not_awaited()

    async def test_missing_account_or_wrong_day_cannot_trigger_booking(self):
        self.api.get_sessions.side_effect = None
        self.api.get_sessions.return_value = [
            {
                "sessionId": "S",
                "sessionDate": "2026-12-17",
                "periods": [{"availableSlots": 1}],
            }
        ]
        self.assertEqual((await self.call(auto_book=True))["status"], "no_match")
        self.api.get_slots.assert_not_awaited()
        self.coordinator.data = None
        with translated_error(self, HomeAssistantError, "account data is unavailable"):
            await self.call(auto_book=True)
        self.api.book_appointment.assert_not_awaited()

    async def test_search_delay_cannot_select_a_slot_that_has_passed(self):
        self.coordinator.data["eligibility"]["nextPossibleAppointmentDate"] = (
            "2026-12-14"
        )
        self.api.get_slots.return_value = [{"time": "T1000", "procedureCode": "PLT"}]
        after_search = datetime(2026, 12, 14, 10, 1, tzinfo=UTC)
        with patch.object(helper, "_provider_now", side_effect=[NOW, after_search]):
            response = await self.call(
                target_date="2026-12-14",
                target_time="10:00",
                auto_book=True,
                min_days_from_last_appointment=0,
            )
        self.assertEqual(response["status"], "no_match")
        self.api.book_appointment.assert_not_awaited()

    async def test_eligibility_change_after_search_stops_real_client_before_post(self):
        session = SimpleNamespace(
            request=AsyncMock(
                side_effect=[
                    Response(
                        {
                            "accessToken": "test-token",
                            "accountDetails": {
                                "donorID": "test-donor",
                                "procedureType": "PLT",
                            },
                        }
                    ),
                    Response(
                        {
                            "sessions": [
                                {
                                    "sessionId": "session",
                                    "sessionDate": "2026-12-16T00:00:00",
                                    "periods": [{"availableSlots": 1}],
                                }
                            ]
                        }
                    ),
                    Response({"slots": [{"time": "T1255", "procedureCode": "PLT"}]}),
                    Response(
                        {
                            "donorID": "test-donor",
                            "procedureType": "PLT",
                            "appointments": [COMPLETED],
                            "eligibility": {
                                "nextPossibleAppointmentDate": "2026-12-17"
                            },
                        }
                    ),
                ]
            )
        )
        self.coordinator.api = BloodDonorApi(session, "test-user", "test-password")
        with (
            patch("custom_components.blood_donor.api._utcnow", return_value=NOW),
            translated_error(self, HomeAssistantError, "current eligibility"),
        ):
            await self.call(auto_book=True)
        self.assertFalse(
            any(
                call.args[1].endswith("/appointments/book")
                for call in session.request.await_args_list
            )
        )

    async def test_concurrent_direct_and_helper_actions_send_one_real_client_post(self):
        appointment = {
            "status": "B",
            "time": "T1255",
            "procedureCode": "PLT",
            "session": {
                "sessionId": "session",
                "sessionDate": "2026-12-16T00:00:00",
                "venue": {"venueId": "venue"},
            },
        }
        current_appointments = [deepcopy(COMPLETED)]

        async def request(method, url, **kwargs):
            if url.endswith("/auth/v2/login"):
                return Response(
                    {
                        "accessToken": "test-token",
                        "accountDetails": {
                            "donorID": "test-donor",
                            "procedureType": "PLT",
                        },
                    }
                )
            if url.endswith("/account/v2/details"):
                return Response(
                    {
                        "donorID": "test-donor",
                        "procedureType": "PLT",
                        "appointments": current_appointments,
                        "eligibility": DATA["eligibility"],
                    }
                )
            if url.endswith("/appointments/book"):
                await asyncio.sleep(0.01)
                current_appointments.append(appointment)
                return Response(appointment)
            if url.endswith("/slots"):
                return Response({"slots": [{"time": "T1255", "procedureCode": "PLT"}]})
            return Response(
                {
                    "sessions": [
                        {
                            "sessionId": "session",
                            "sessionDate": "2026-12-16T00:00:00",
                            "periods": [{"availableSlots": 1}],
                        }
                    ]
                }
            )

        session = SimpleNamespace(request=AsyncMock(side_effect=request))
        self.coordinator.api = BloodDonorApi(session, "test-user", "test-password")
        with patch("custom_components.blood_donor.api._utcnow", return_value=NOW):
            direct, planned = await asyncio.gather(
                self.hass.services.async_call(
                    "blood_donor",
                    "book_appointment",
                    {
                        "session_id": "session",
                        "session_date": "2026-12-16",
                        "session_time": "T1255",
                        "venue_id": "venue",
                        "procedure_code": "PLT",
                    },
                    blocking=True,
                    return_response=True,
                ),
                self.call(auto_book=True),
            )
        self.assertEqual(
            (direct["status"], planned["status"]), ("confirmed", "confirmed")
        )
        booking_posts = [
            call
            for call in session.request.await_args_list
            if call.args[1].endswith("/appointments/book")
        ]
        self.assertEqual(len(booking_posts), 1)


class PlanningLogicTests(unittest.TestCase):
    def test_unknown_or_uncompleted_history_never_becomes_a_donation(self):
        histories = [
            {},
            {"appointments": None},
            {"appointments": [None]},
            {"appointments": []},
            {"appointments": [{"session": {"sessionDate": "bad"}}]},
            {"appointments": [{**COMPLETED, "status": "B"}]},
            {"appointments": [{**COMPLETED, "status": "cancelled"}]},
            {"appointments": [{**COMPLETED, "status": "C"}]},
            {"appointments": [{**COMPLETED, "session": {"sessionDate": "2026-12-20"}}]},
            {"appointments": [COMPLETED], "appointments_available": False},
        ]
        for data in histories:
            with self.subTest(data=data):
                self.assertIsNone(helper.last_completed_donation(data, NOW))
        self.assertEqual(helper.last_completed_donation(DATA, NOW), date(2026, 11, 20))

    def test_completed_flag_and_ambiguous_history(self):
        done = scheduled("2026-12-04", isCompleted=True)
        older = scheduled("2026-12-01")
        newer = scheduled("2026-12-07")
        for items, expected in [
            ([older, done], date(2026, 12, 4)),
            ([done, newer], None),
            ([{**COMPLETED, "isCompleted": False}], None),
            ([{**done, "cancelled": True}], None),
        ]:
            with self.subTest(items=items):
                data = normalize_account_data({"appointments": items})
                self.assertEqual(helper.last_completed_donation(data, NOW), expected)

    def test_spacing_checks_both_appointments_and_provider_date(self):
        future = scheduled("2027-01-06")
        data = {
            **DATA,
            "appointments": [
                COMPLETED,
                future,
                scheduled("2027-02-01", isCancelled=True),
            ],
        }
        constraints = helper.planning_constraints(data, NOW, 14)
        self.assertEqual(constraints.last_donation_date, date(2026, 11, 20))
        self.assertEqual(constraints.earliest_date, date(2027, 1, 20))
        self.assertIsNone(helper.planning_constraints(data, NOW, 0).spacing_from_date)
        for change in [
            {"appointments_available": False},
            {"appointments": [future, {}]},
            {"eligibility": {}},
            {"appointments": [scheduled("2027-01-06", isCancelled=True)]},
            {"appointments": [scheduled("2027-01-06", isCompleted=True)]},
        ]:
            with self.subTest(change=change):
                self.assertFalse(
                    helper.planning_constraints(
                        {**data, **change}, NOW, 14
                    ).automatic_booking_allowed
                )

    def test_user_spacing_cannot_weaken_provider_eligibility(self):
        constraints = helper.planning_constraints(DATA, NOW, 0)
        self.assertEqual(constraints.earliest_date, date(2026, 12, 15))
        self.assertEqual(
            helper.planning_constraints(DATA, NOW, 30).earliest_date, date(2026, 12, 20)
        )

    def test_nearest_slot_ties_are_deterministic_and_wrong_or_invalid_slots_are_skipped(
        self,
    ):
        session = {"session_id": "session", "session_date": "2026-12-16T00:00:00"}
        slots = [
            None,
            {"time": "12:55:01"},
            {"time": "T1255", "procedureCode": "PLT\n"},
            {"time": "T1305", "procedureCode": "PLT"},
            {"time": "T1255", "procedureCode": "WB"},
            {"time": None},
            {"time": "T2400"},
            {"time": "T1245", "procedureCode": "PLT"},
        ]
        result = helper.select_best_slot(
            [(session, slots)],
            target_date=date(2026, 12, 16),
            target_time="12:55",
            tolerance_hours=1,
            now=NOW,
            procedure_code="PLT",
            venue_id="venue",
        )
        self.assertEqual(result["time"], "12:45")
        self.assertEqual(result["procedure_code"], "PLT")

    def test_already_passed_today_slot_is_not_selected(self):
        session = {"session_id": "session", "session_date": "2026-12-14T00:00:00"}
        result = helper.select_best_slot(
            [(session, [{"time": "T0800"}])],
            target_date=date(2026, 12, 14),
            target_time="08:00",
            tolerance_hours=1,
            now=NOW,
            procedure_code="PLT",
            venue_id="venue",
        )
        self.assertIsNone(result)


class HistoryRefreshTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_history_refresh_does_not_fabricate_sixty_days(self):
        coordinator = SimpleNamespace(
            data=deepcopy(DATA), last_update_success=False, async_refresh=AsyncMock()
        )
        self.assertIsNone(await helper.get_last_donation_date(None, coordinator))
        coordinator.async_refresh.assert_awaited_once()
        coordinator.async_refresh.side_effect = RuntimeError("PRIVATE")
        self.assertIsNone(await helper.get_last_donation_date(None, coordinator))
