"""Regression coverage for the actual Home Assistant sensor and calendar classes."""

import unittest
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from homeassistant.components.sensor import SensorDeviceClass

from custom_components.blood_donor import calendar, sensor
from custom_components.blood_donor.utils import normalize_account_data

SENSOR_TYPES = (
    sensor.BloodDonorNextAppointmentSensor,
    sensor.BloodDonorDonationCreditSensor,
    sensor.BloodDonorTotalAppointmentsSensor,
    sensor.BloodDonorAwardStateSensor,
    sensor.BloodDonorTotalAwardsSensor,
    sensor.BloodDonorNextMilestoneSensor,
)


def appointment(clock="T1255", day="2099-07-01", **fields):
    return {
        "time": clock,
        "procedureDescription": "Whole Blood",
        "session": {
            "sessionId": "fixture-session",
            "sessionDate": f"{day}T00:00:00",
            "venue": {
                "venueName": "Fixture Venue",
                "address": {"lines": ["Fixture Road"], "postcode": "FIXTURE"},
            },
        },
        **fields,
    }


def coordinator(**values):
    return SimpleNamespace(
        api=SimpleNamespace(donor_id="fixture-donor", procedure_type="PLT"),
        data=normalize_account_data(
            {
                "appointments": [appointment()],
                "donationCredit": 50,
                "bloodGroup": "Fixture",
                "awards": {
                    "awardState": "Fixture state",
                    "registrationDate": "2000-01-01",
                    "totalCredits": 50,
                    "totalAwards": 1,
                    "showAsAchievement": True,
                    "awards": [
                        {
                            "title": "First",
                            "creditCriteria": 10,
                            "isAchieved": True,
                            "awardedDate": "2026-01-01",
                        },
                        {"title": "Next", "creditCriteria": 100, "isAchieved": False},
                    ],
                },
                **values,
            }
        ),
        last_update_success=True,
    )


def device_field(info, name):
    """DeviceInfo was a dict before Home Assistant moved to a dataclass."""
    return info[name] if isinstance(info, dict) else getattr(info, name)


class SensorEntityTests(unittest.TestCase):
    def test_native_values_and_existing_unique_ids(self):
        coord = coordinator()
        entities = [entity_type(coord) for entity_type in SENSOR_TYPES]
        expected = (
            ("next_appointment", date(2099, 7, 1)),
            ("donation_credit", 50),
            ("total_appointments", 1),
            ("award_state", "Fixture state"),
            ("total_awards", 1),
            ("next_milestone", "Next"),
        )
        for entity, (suffix, value) in zip(entities, expected, strict=True):
            with self.subTest(entity=type(entity).__name__):
                self.assertEqual(entity.unique_id, f"fixture-donor_{suffix}")
                self.assertEqual(entity.native_value, value)
                self.assertTrue(entity.has_entity_name)
                self.assertTrue(entity.available)
                self.assertEqual(
                    device_field(entity.device_info, "identifiers"),
                    {("blood_donor", "fixture-donor")},
                )
        self.assertEqual(entities[0].device_class, SensorDeviceClass.DATE)
        self.assertEqual(entities[1].native_unit_of_measurement, "units")

    def test_entity_and_device_identity_cannot_change_after_refresh(self):
        coord = coordinator()
        entities = [
            entity_type(coord)
            for entity_type in (*SENSOR_TYPES, calendar.BloodDonorCalendar)
        ]
        ids = [entity.unique_id for entity in entities]
        coord.api.donor_id = "another-fixture"
        coord.data = normalize_account_data({"appointments": [], "awards": None})
        self.assertEqual([entity.unique_id for entity in entities], ids)
        for entity in entities:
            self.assertEqual(
                device_field(entity.device_info, "identifiers"),
                {("blood_donor", "fixture-donor")},
            )
            self.assertIsNone(device_field(entity.device_info, "serial_number"))
            self.assertEqual(device_field(entity.device_info, "model"), "Donor account")

    def test_missing_validated_identity_is_rejected(self):
        coord = coordinator()
        coord.api.donor_id = None
        with self.assertRaisesRegex(ValueError, "validated donor identity"):
            sensor.BloodDonorDonationCreditSensor(coord)

    def test_availability_failure_and_recovery(self):
        coord = coordinator()
        entities = [
            entity_type(coord)
            for entity_type in (*SENSOR_TYPES, calendar.BloodDonorCalendar)
        ]
        coord.last_update_success = False
        self.assertTrue(all(not entity.available for entity in entities))
        coord.last_update_success = True
        self.assertTrue(all(entity.available for entity in entities))
        coord.data = None
        self.assertTrue(all(not entity.available for entity in entities))
        for entity in entities[:-1]:
            self.assertIsNone(entity.native_value)
            self.assertIsInstance(entity.extra_state_attributes or {}, dict)
        self.assertIsNone(entities[-1].event)

    def test_failed_awards_leave_healthy_account_entities_available(self):
        coord = coordinator(awards=None)
        for entity_type in SENSOR_TYPES[:3]:
            self.assertTrue(entity_type(coord).available)
        for entity_type in SENSOR_TYPES[3:]:
            entity = entity_type(coord)
            self.assertFalse(entity.available)
            self.assertIsNone(entity.native_value)

    def test_partial_awards_are_unknown_without_completed_milestones(self):
        for awards in (
            {"registrationDate": "2000-01-01"},
            {"awards": [], "totalCredits": 50},
        ):
            coord = coordinator(awards=awards)
            self.assertIsNone(sensor.BloodDonorTotalAwardsSensor(coord).native_value)
            milestone = sensor.BloodDonorNextMilestoneSensor(coord)
            self.assertIsNone(milestone.native_value)
            self.assertEqual(milestone.extra_state_attributes, {})

    def test_valid_zero_awards_and_milestone_progress_remain_distinct(self):
        coord = coordinator()
        milestone = sensor.BloodDonorNextMilestoneSensor(coord)
        self.assertEqual(milestone.extra_state_attributes["credits_needed"], 50)
        self.assertEqual(milestone.extra_state_attributes["progress_percentage"], 50)
        coord.data["awards"]["totalCredits"] = 100
        self.assertEqual(milestone.native_value, "All milestones achieved")
        self.assertEqual(milestone.extra_state_attributes["progress_percentage"], 100)
        coord.data["awards"]["totalAwards"] = 0
        self.assertEqual(sensor.BloodDonorTotalAwardsSensor(coord).native_value, 0)

    def test_malformed_awards_cannot_crash_sorting_or_imply_achievement(self):
        coord = coordinator(
            awards={
                "totalCredits": 50,
                "awards": [
                    None,
                    {"title": None, "creditCriteria": None, "isAchieved": True},
                    {"title": "Fixture", "creditCriteria": 10, "isAchieved": True},
                ],
            }
        )
        state = sensor.BloodDonorAwardStateSensor(coord)
        self.assertIsNone(state.native_value)
        self.assertEqual(
            state.extra_state_attributes["achieved_awards"][0]["title"], "Fixture"
        )
        self.assertIsNone(sensor.BloodDonorNextMilestoneSensor(coord).native_value)

    def test_eligibility_remains_visible_without_bookings(self):
        coord = coordinator(
            appointments=[],
            eligibility={"nextPossibleAppointmentDate": "2099-07-02T00:00:00"},
        )
        entity = sensor.BloodDonorNextAppointmentSensor(coord)
        self.assertTrue(entity.available)
        self.assertIsNone(entity.native_value)
        self.assertEqual(
            entity.extra_state_attributes,
            {"next_possible_appointment": "2099-07-02", "appointments": []},
        )
        self.assertEqual(
            sensor.BloodDonorTotalAppointmentsSensor(coord).native_value, 0
        )

    def test_malformed_neighbour_retains_valid_next_but_count_is_unknown(self):
        coord = coordinator(
            appointments=[appointment(clock=None), appointment("T0900")]
        )
        next_entity = sensor.BloodDonorNextAppointmentSensor(coord)
        self.assertTrue(next_entity.available)
        self.assertEqual(next_entity.native_value, date(2099, 7, 1))
        self.assertEqual(next_entity.extra_state_attributes["time"], "9:00 AM")
        self.assertIsNone(sensor.BloodDonorTotalAppointmentsSensor(coord).native_value)
        self.assertTrue(calendar.BloodDonorCalendar(coord).available)

    def test_missing_history_differs_from_empty_history(self):
        coord = coordinator(appointments=None)
        self.assertFalse(sensor.BloodDonorNextAppointmentSensor(coord).available)
        self.assertFalse(calendar.BloodDonorCalendar(coord).available)
        self.assertIsNone(sensor.BloodDonorTotalAppointmentsSensor(coord).native_value)

    def test_upcoming_sensor_excludes_past_and_cancelled_and_sorts_times(self):
        coord = coordinator(
            appointments=[
                appointment("T1700"),
                appointment("T0900"),
                appointment("T0800", status="cancelled"),
                appointment("T0900", "2000-01-01"),
            ]
        )
        entity = sensor.BloodDonorTotalAppointmentsSensor(coord)
        self.assertEqual(entity.native_value, 2)
        self.assertEqual(
            [
                item["time"]
                for item in entity.extra_state_attributes["all_appointments"]
            ],
            ["0900", "1700"],
        )

    def test_optional_venue_fields_never_crash_attributes_or_calendar(self):
        item = appointment(procedureDescription=None)
        item["session"]["venue"] = None
        coord = coordinator(
            appointments=[item], awards={"registrationDate": []}, bloodGroup=[]
        )
        attributes = sensor.BloodDonorNextAppointmentSensor(
            coord
        ).extra_state_attributes
        self.assertEqual(attributes["venue"], "Unknown")
        self.assertEqual(attributes["address"], "")
        self.assertEqual(attributes["procedure"], "Blood Donation")
        self.assertIsNotNone(calendar.BloodDonorCalendar(coord).event)


class CalendarEntityTests(unittest.IsolatedAsyncioTestCase):
    async def test_event_uses_next_full_timestamp_with_stable_uid(self):
        coord = coordinator(
            appointments=[
                appointment("T1700"),
                appointment("T0900"),
                appointment("T0900", "2000-01-01"),
            ]
        )
        entity = calendar.BloodDonorCalendar(coord)
        self.assertEqual(entity.unique_id, "fixture-donor_calendar")
        self.assertEqual(entity.event.start.hour, 9)
        self.assertEqual(entity.event.uid, "fixture-session_2099-07-01_0900")
        self.assertEqual(entity.event.location, "Fixture Venue")
        self.assertEqual(entity.event.summary, "Whole Blood Donation")

    async def test_calendar_range_overlap_boundaries_and_order(self):
        coord = coordinator(
            appointments=[
                appointment("T1000"),
                appointment("T0910", appointmentId="fixture-id"),
                appointment("T0815"),
                appointment("T0830"),
                appointment("T0915", status="cancelled"),
            ]
        )
        coord.data["appointments"].reverse()
        entity = calendar.BloodDonorCalendar(coord)
        # July clocks are BST: 08:00 UTC is 09:00 at the provider.
        events = await entity.async_get_events(
            Mock(),
            datetime(2099, 7, 1, 8, tzinfo=UTC),
            datetime(2099, 7, 1, 9, tzinfo=UTC),
        )
        self.assertEqual(
            [(event.start.hour, event.start.minute) for event in events],
            [(8, 30), (9, 10)],
        )
        self.assertEqual(events[1].uid, "fixture-id")
        self.assertEqual(events[0].end - events[0].start, timedelta(minutes=45))

    async def test_past_completed_event_is_available_in_historical_range(self):
        coord = coordinator(
            appointments=[appointment("T0900", "2000-01-01", status="completed")]
        )
        entity = calendar.BloodDonorCalendar(coord)
        self.assertIsNone(entity.event)
        events = await entity.async_get_events(
            Mock(), datetime(2000, 1, 1, tzinfo=UTC), datetime(2000, 1, 2, tzinfo=UTC)
        )
        self.assertEqual(len(events), 1)

    async def test_platform_setup_uses_runtime_data_without_redundant_refresh(self):
        coord = coordinator()
        entry = SimpleNamespace(runtime_data=coord)
        add_sensors = Mock()
        add_calendar = Mock()
        await sensor.async_setup_entry(Mock(), entry, add_sensors)
        await calendar.async_setup_entry(Mock(), entry, add_calendar)
        self.assertEqual(len(add_sensors.call_args.args), 1)
        self.assertEqual(len(add_sensors.call_args.args[0]), 6)
        self.assertEqual(len(add_calendar.call_args.args), 1)
        self.assertEqual(len(add_calendar.call_args.args[0]), 1)
        self.assertIs(add_calendar.call_args.args[0][0].coordinator, coord)

    async def test_calendar_uses_local_range_and_omits_stale_data(self):
        coord = coordinator()
        entity = calendar.BloodDonorCalendar(coord)
        start, end = datetime(2099, 7, 1, 12), datetime(2099, 7, 1, 13)
        events = await entity.async_get_events(Mock(), start, end)
        self.assertEqual(len(events), 1)
        coord.last_update_success = False
        self.assertIsNone(entity.event)
        self.assertEqual(await entity.async_get_events(Mock(), start, end), [])


if __name__ == "__main__":
    unittest.main()
