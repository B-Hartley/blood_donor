"""Exercise the shipped blueprint through HA's automation engine with no network."""

from pathlib import Path

import pytest
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_mock_service

from custom_components.blood_donor.booking_helper import SERVICE_SCHEMA_BOOKING_HELPER

FILE = Path("blueprints/automation/blood_donor.yaml")
SENSOR = "sensor.donation_credit"
INPUTS = {"credit": SENSOR, "venue": "venue", "procedure": "WB", "spacing": 84}
OPTIONAL = {"calendars": ["calendar.personal"], "destinations": ["notify.personal"]}


async def install(hass, *, outcome=None, **options):
    entry = MockConfigEntry(domain="blood_donor")
    entry.add_to_hass(hass)
    er.async_get(hass).async_get_or_create(
        "sensor",
        "blood_donor",
        "credit",
        suggested_object_id="donation_credit",
        config_entry=entry,
    )
    hass.states.async_set(SENSOR, "1", {"unit_of_measurement": "units"})
    calls = []

    async def helper(call):
        calls.append(call.data)
        if outcome == "error":
            raise HomeAssistantError("synthetic failure")
        if outcome:
            return {"status": outcome, "message": outcome, "appointment": None}
        status = "confirmed" if call.data["auto_book"] else "preview"
        return {
            "status": status,
            "message": status,
            "warnings": [],
            "appointment": {
                "date": "2027-07-07",
                "time": "13:00",
                "start": "2027-07-07T13:00:00+01:00",
                "procedure_code": call.data["procedure_code"],
            },
        }

    hass.services.async_register(
        "blood_donor",
        "booking_helper",
        helper,
        schema=SERVICE_SCHEMA_BOOKING_HELPER,
        supports_response=SupportsResponse.OPTIONAL,
    )

    def copy_file():
        dest = Path(hass.config.path(str(FILE)))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(FILE.read_bytes())

    await hass.async_add_executor_job(copy_file)
    instance = {
        "alias": "Donation test",
        "use_blueprint": {"path": FILE.name, "input": {**INPUTS, **options}},
    }
    assert await async_setup_component(hass, "automation", {"automation": [instance]})
    await hass.async_block_till_done()
    assert hass.states.is_state("automation.donation_test", "on")
    return entry, calls


async def run_manual(hass):
    await hass.services.async_call(
        "automation",
        "trigger",
        {"entity_id": "automation.donation_test"},
        blocking=True,
    )
    await hass.async_block_till_done()


async def test_default_preview(hass):
    entry, calls = await install(hass)
    await run_manual(hass)
    assert calls[0]["config_entry_id"] == entry.entry_id
    assert calls[0]["auto_book"] is False
    assert calls[0]["max_upcoming"] == 1
    assert calls[0]["procedure_code"] == "WB"
    assert calls[0]["min_days_from_last_appointment"] == 84


@pytest.mark.parametrize(
    ("procedure", "duration", "end"),
    [("WB", 0, "13:45"), ("PLT", 0, "14:30"), ("PLT", 60, "14:00")],
)
async def test_credit_and_manual_runs(hass, procedure, duration, end):
    notifications = async_mock_service(hass, "notify", "send_message")
    events = async_mock_service(hass, "calendar", "create_event")
    _, calls = await install(
        hass, **OPTIONAL, book=True, procedure=procedure, duration=duration
    )
    await run_manual(hass)
    assert not calls[0]["auto_book"]
    assert "Manual run" in notifications[0].data["message"]
    assert not events
    for value in ("unknown", "2", "1", "2"):
        hass.states.async_set(SENSOR, value, {"unit_of_measurement": "units"})
        await hass.async_block_till_done()
    assert len(calls) == 2
    assert calls[1]["auto_book"] is True
    assert "credit increased" in notifications[1].data["message"]
    assert len(events) == 1
    assert events[0].data["end_date_time"] == f"2027-07-07T{end}:00+01:00"


async def test_manual_booking_requires_both_switches(hass):
    _, calls = await install(hass, book=True, manual_book=True)
    await run_manual(hass)
    assert calls[0]["auto_book"] is True


@pytest.mark.parametrize(
    "outcome", ["limit_reached", "no_match", "rejected", "unknown"]
)
async def test_no_calendar_copy_without_confirmation(hass, outcome):
    notifications = async_mock_service(hass, "notify", "send_message")
    events = async_mock_service(hass, "calendar", "create_event")
    await install(hass, outcome=outcome, book=True, manual_book=True, **OPTIONAL)
    await run_manual(hass)
    assert outcome in notifications[0].data["message"]
    assert not events


async def test_wrong_sensor_or_manual_opt_in_alone_cannot_book(hass):
    _, calls = await install(hass, manual_book=True)
    await run_manual(hass)
    assert not calls[0]["auto_book"]
    hass.states.async_set(SENSOR, "3")
    await hass.async_block_till_done()
    await run_manual(hass)
    assert len(calls) == 1


async def test_service_error_never_retries_or_adds_calendar_event(hass):
    notifications = async_mock_service(hass, "notify", "send_message")
    events = async_mock_service(hass, "calendar", "create_event")
    _, calls = await install(
        hass, outcome="error", book=True, manual_book=True, **OPTIONAL
    )
    await run_manual(hass)
    assert len(calls) == 1
    assert "Check your account" in notifications[0].data["message"]
    assert not events
