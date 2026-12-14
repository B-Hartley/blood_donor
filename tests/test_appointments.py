"""Appointment normalization and selection with synthetic provider data."""

import unittest
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from homeassistant.util import dt as dt_util

from custom_components.blood_donor.utils import (
    PROVIDER_TIME_ZONE,
    appointment_end,
    appointment_is_active,
    appointment_start,
    get_next_appointment,
    normalize_account_data,
    number_value,
    provider_date,
    upcoming_appointments,
)


def appointment(day="2026-12-14", clock="T1255", **fields):
    """Build a synthetic appointment without real personal information."""
    return {
        "session": {"sessionId": "fixture-session", "sessionDate": f"{day}T00:00:00"},
        "time": clock,
        "procedureDescription": "Whole Blood",
        **fields,
    }


class AppointmentTimeTests(unittest.TestCase):
    def test_slot_clock_formats_and_explicit_dates(self):
        for clock in ("T1255", "1255", "12:55", "12:55:00"):
            with self.subTest(clock=clock):
                item = appointment("2026-07-01", clock)
                item["session"]["sessionDate"] = "2026-07-01T00:00:00+01:00"
                self.assertEqual(
                    appointment_start(item),
                    datetime(2026, 7, 1, 12, 55, tzinfo=PROVIDER_TIME_ZONE),
                )

    def test_unknown_time_never_becomes_noon_or_midnight(self):
        for clock in (None, "", 1255, [], "1:00", "T1", "24:00", "12:60", "12:55:60"):
            with self.subTest(clock=clock):
                self.assertIsNone(appointment_start(appointment(clock=clock)))
                self.assertIsNone(appointment_end(appointment(clock=clock)))
        item = appointment()
        del item["time"]
        self.assertIsNone(appointment_start(item))

    def test_malformed_session_or_date_is_unknown(self):
        for item in (None, [], {}, {"session": None}, {"session": []}):
            with self.subTest(item=item):
                self.assertIsNone(appointment_start(item))
        for value in (None, False, {}, "not-a-date", "2026-02-30"):
            with self.subTest(value=value):
                item = appointment()
                item["session"]["sessionDate"] = value
                self.assertIsNone(appointment_start(item))

    def test_provider_timezone_is_independent_of_home_assistant(self):
        original_zone = dt_util.DEFAULT_TIME_ZONE
        self.addCleanup(dt_util.set_default_time_zone, original_zone)
        dt_util.set_default_time_zone(ZoneInfo("America/Los_Angeles"))
        winter = appointment_start(appointment("2026-12-14", "09:00"))
        summer = appointment_start(appointment("2026-07-01", "09:00"))
        self.assertEqual(winter.hour, 9)
        self.assertEqual(winter.utcoffset(), timedelta(0))
        self.assertEqual(summer.hour, 9)
        self.assertEqual(summer.utcoffset(), timedelta(hours=1))
        self.assertEqual(summer.astimezone(UTC).hour, 8)

    def test_nonexistent_or_ambiguous_slot_time_is_unknown(self):
        self.assertIsNone(appointment_start(appointment("2026-03-29", "01:30")))
        self.assertIsNone(appointment_start(appointment("2026-10-25", "01:30")))

    def test_display_durations_keep_elapsed_time_across_clock_change(self):
        for code, minutes in (("WB", 45), ("PLT", 90), ("PLS", 60)):
            with self.subTest(code=code):
                item = appointment("2026-03-29", "00:45", procedureCode=code)
                duration = appointment_end(item).astimezone(UTC) - appointment_start(
                    item
                ).astimezone(UTC)
                self.assertEqual(duration, timedelta(minutes=minutes))
        end = appointment_end(appointment("2026-03-29", "00:45"))
        self.assertEqual(
            (end.hour, end.minute, end.utcoffset()), (2, 30, timedelta(hours=1))
        )

    def test_provider_dates_reject_wrong_scalar_types(self):
        self.assertEqual(provider_date("2026-07-01T00:00:00+01:00"), date(2026, 7, 1))
        self.assertEqual(provider_date(date(2026, 7, 1)), date(2026, 7, 1))
        self.assertEqual(
            provider_date(datetime(2026, 7, 1, tzinfo=UTC)), date(2026, 7, 1)
        )
        for value in (None, False, 12345, [], "invalid"):
            self.assertIsNone(provider_date(value))


class AppointmentSelectionTests(unittest.TestCase):
    def test_current_then_upcoming_full_time_order_and_malformed_neighbour(self):
        current = appointment(clock="T0900")
        later = appointment(clock="T1700")
        tomorrow = appointment("2026-12-15", "T0900")
        items = [
            tomorrow,
            appointment("2026-12-13", "T0900"),
            {"session": None},
            later,
            appointment(clock="T0800"),
            current,
        ]
        now = datetime(2026, 12, 14, 9, 15, tzinfo=UTC)
        self.assertEqual(upcoming_appointments(items, now), [current, later, tomorrow])
        self.assertIs(get_next_appointment(items, now), current)
        self.assertIs(
            get_next_appointment(items, datetime(2026, 12, 14, 9, 45, tzinfo=UTC)),
            later,
        )

    def test_cancelled_and_completed_are_not_next_appointments(self):
        now = datetime(2026, 12, 14, 8, tzinfo=UTC)
        valid = appointment(clock="T1000")
        for changes in (
            {"status": "Cancelled"},
            {"statusDescription": "canceled"},
            {"isCancelled": True},
            {"isCanceled": True},
            {"cancelled": True},
            {"appointmentStatus": "completed"},
            {"status": "donated"},
            {"isCompleted": True},
        ):
            with self.subTest(changes=changes):
                inactive = appointment(clock="T0900", **changes)
                self.assertFalse(appointment_is_active(inactive))
                self.assertIs(get_next_appointment([inactive, valid], now), valid)
        self.assertTrue(appointment_is_active(appointment(status="B")))
        self.assertTrue(appointment_is_active(appointment(status="C")))

    def test_all_past_or_malformed_has_no_next_event(self):
        now = datetime(2026, 12, 15, tzinfo=UTC)
        self.assertIsNone(
            get_next_appointment([appointment(), appointment(clock=None)], now)
        )
        for value in (None, {}, "appointments", []):
            self.assertIsNone(get_next_appointment(value, now))


class AccountNormalizationTests(unittest.TestCase):
    def test_healthy_rows_survive_partial_data_without_mutating_source(self):
        valid = appointment(clock="T1700")
        earlier = appointment(clock="T0900", status="cancelled")
        raw = {
            "appointments": [valid, {"session": None}, earlier],
            "donationCredit": "12",
            "bloodGroup": "fixture",
        }
        original = deepcopy(raw)
        data = normalize_account_data(raw)
        self.assertEqual(raw, original)
        self.assertEqual(
            [row["time"] for row in data["appointments"]], ["T0900", "T1700"]
        )
        self.assertEqual(data["appointments"][0]["status"], "cancelled")
        self.assertFalse(data["appointments_available"])
        self.assertEqual(data["donationCredit"], 12)
        self.assertNotIn("bloodGroup", data)
        self.assertIsInstance(data["appointments"][0]["_start"], datetime)

    def test_private_response_fields_are_not_cached(self):
        row = appointment(email="PRIVATE")
        row["session"].update(
            notes="PRIVATE", venue={"venueName": "OK", "contact": "PRIVATE"}
        )
        snapshot = normalize_account_data(
            {
                "accessToken": "PRIVATE",
                "appointments": [row],
                "eligibility": {"reason": "PRIVATE"},
                "awards": {"name": "PRIVATE", "awards": [{"email": "PRIVATE"}]},
            }
        )
        self.assertNotIn("PRIVATE", repr(snapshot))
        self.assertTrue(snapshot["appointments_available"])

    def test_empty_appointments_differ_from_unavailable_history(self):
        self.assertTrue(
            normalize_account_data({"appointments": []})["appointments_available"]
        )
        self.assertFalse(normalize_account_data({})["appointments_available"])
        for value in (None, "bad", {}, True):
            self.assertFalse(
                normalize_account_data({"appointments": value})[
                    "appointments_available"
                ]
            )

    def test_repeated_normalization_preserves_incomplete_history(self):
        data = normalize_account_data(
            {"appointments": [appointment(), None], "awards": {"awards": [None]}}
        )
        normalized_again = normalize_account_data(data)
        self.assertFalse(normalized_again["appointments_available"])
        self.assertFalse(normalized_again["awards"]["_awards_complete"])
        self.assertEqual(normalized_again, data)

    def test_missing_venue_address_and_procedure_are_safe(self):
        item = appointment(procedureDescription=None)
        item["session"]["venue"] = {
            "venueName": [],
            "address": {"lines": [None, 2, " Fixture Road ", ""], "postcode": None},
        }
        normalized = normalize_account_data({"appointments": [item]})["appointments"][0]
        self.assertEqual(normalized["procedureDescription"], "Blood Donation")
        self.assertEqual(normalized["session"]["venue"]["venueName"], "Unknown")
        self.assertEqual(
            normalized["session"]["venue"]["address"]["lines"], ["Fixture Road"]
        )
        self.assertEqual(normalized["session"]["venue"]["address"]["postcode"], "")

    def test_upstream_cannot_supply_internal_cached_times(self):
        item = appointment(clock=None)
        item["_start"] = datetime(2026, 12, 14, 12, tzinfo=UTC)
        item["_end"] = datetime(2026, 12, 14, 13, tzinfo=UTC)
        data = normalize_account_data({"appointments": [item]})
        self.assertEqual(data["appointments"], [])
        self.assertFalse(data["appointments_available"])

    def test_awards_missing_and_partial_never_become_zero(self):
        for value in (None, [], "invalid"):
            self.assertIsNone(normalize_account_data({"awards": value})["awards"])
        awards = normalize_account_data({"awards": {"registrationDate": "2000-01-01"}})[
            "awards"
        ]
        self.assertIsNone(awards["totalAwards"])
        self.assertIsNone(awards["totalCredits"])
        self.assertIsNone(awards["awardState"])
        self.assertFalse(awards["_awards_complete"])

    def test_malformed_award_rows_preserve_known_counts(self):
        data = normalize_account_data(
            {
                "awards": {
                    "totalAwards": 2,
                    "totalCredits": 20,
                    "awards": [None, {"title": "Fixture", "creditCriteria": None}],
                }
            }
        )
        self.assertEqual(data["awards"]["totalAwards"], 2)
        self.assertEqual(data["awards"]["totalCredits"], 20)
        self.assertFalse(data["awards"]["_awards_complete"])

    def test_counts_are_finite_nonnegative_and_not_boolean(self):
        for value in (
            None,
            True,
            False,
            float("nan"),
            float("inf"),
            -1,
            "-1",
            "bad",
            {},
        ):
            with self.subTest(value=value):
                self.assertIsNone(number_value(value))
        self.assertEqual(number_value(0), 0)
        self.assertEqual(number_value("20"), 20)
        self.assertEqual(number_value(2.5), 2.5)
        self.assertIsNone(number_value(2.5, integer=True))


if __name__ == "__main__":
    unittest.main()
