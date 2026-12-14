"""Integration boundaries: real Home Assistant entries, states, and shutdown."""

from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.blood_donor.api import AuthenticationError, CannotConnect
from custom_components.blood_donor.const import (
    APPOINTMENT_SCAN_INTERVAL,
    DOMAIN,
    STANDARD_SCAN_INTERVAL,
)
from custom_components.blood_donor.coordinator import BloodDonorDataUpdateCoordinator

CREDENTIALS = {"username": "person@example.invalid", "password": "test-password"}
ACCOUNT = {
    "donorID": "donor-test",
    "donationCredit": 10,
    "appointments": [],
    "eligibility": {"nextPossibleAppointmentDate": "2027-01-01T00:00:00"},
    "awards": None,
}


@pytest.fixture
def setup_api():
    api = Mock(
        donor_id="donor-test",
        procedure_type="WB",
        get_data=AsyncMock(return_value=ACCOUNT),
        async_stop_bookings=AsyncMock(),
    )
    with patch("custom_components.blood_donor.BloodDonorApi", return_value=api):
        yield api


async def test_setup_creates_entities_and_backfills_identity_then_unloads(
    hass, setup_api
):
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert entry.unique_id == "donor-test"
    coordinator = entry.runtime_data
    assert coordinator.api is setup_api
    registry = er.async_get(hass)
    unique_ids = {
        entity.unique_id
        for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    assert unique_ids == {
        "donor-test_next_appointment",
        "donor-test_donation_credit",
        "donor-test_total_appointments",
        "donor-test_award_state",
        "donor-test_total_awards",
        "donor-test_next_milestone",
        "donor-test_calendar",
    }
    coordinator.session_cache["sample"] = {"venue_id": "TEST"}
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    setup_api.async_stop_bookings.assert_awaited_once()
    assert not coordinator.session_cache
    assert coordinator._cancel_boundary is None
    assert all(
        hass.services.has_service(DOMAIN, name)
        for name in [
            "refresh",
            "available_appointments",
            "session_slots",
            "venue_search",
            "book_appointment",
            "booking_helper",
        ]
    )
    setup_api._session.close.assert_not_called()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data is not coordinator
    assert not entry.runtime_data.session_cache
    assert entry.unique_id == "donor-test"


async def test_existing_entity_id_is_preserved(hass, setup_api):
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "donor-test_donation_credit",
        suggested_object_id="my_existing_donation_count",
        config_entry=entry,
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(old.entity_id).unique_id == "donor-test_donation_credit"
    assert hass.states.get(old.entity_id).state == "10"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (AuthenticationError(), ConfigEntryState.SETUP_ERROR),
        (CannotConnect(), ConfigEntryState.SETUP_RETRY),
    ],
)
async def test_failed_first_refresh_does_not_create_entities(
    hass, setup_api, error, expected
):
    setup_api.get_data.side_effect = error
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is expected
    registry = er.async_get(hass)
    assert not er.async_entries_for_config_entry(registry, entry.entry_id)
    assert hass.services.has_service(DOMAIN, "refresh")


async def test_duplicate_legacy_entry_cannot_load_second_account(hass, setup_api):
    MockConfigEntry(
        domain=DOMAIN, unique_id="donor-test", data=CREDENTIALS
    ).add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert not er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


async def test_changed_provider_identity_rejected(hass, setup_api):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="original-donor", data=CREDENTIALS)
    entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert entry.unique_id == "original-donor"


async def test_actions_registered_without_loaded_accounts(hass):
    assert await async_setup_component(hass, DOMAIN, {})
    assert hass.services.has_service(DOMAIN, "booking_helper")


def appointment(day, time="T0900", status="B"):
    return {
        "session": {"sessionDate": day},
        "time": time,
        "status": status,
        "procedureCode": "WB",
    }


async def test_poll_boundary_wakes_before_next_daily_poll_and_cleans_up(hass, freezer):
    freezer.move_to("2026-12-14 22:00:00+00:00")
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    entry.add_to_hass(hass)
    api = Mock(
        get_data=AsyncMock(
            return_value={**ACCOUNT, "appointments": [appointment("2026-12-15")]}
        )
    )
    coordinator = BloodDonorDataUpdateCoordinator(hass, api, entry)
    coordinator.data = await coordinator._async_update_data()
    assert coordinator.update_interval == STANDARD_SCAN_INTERVAL
    assert coordinator._cancel_boundary is not None
    with patch.object(
        coordinator, "async_request_refresh", new_callable=AsyncMock
    ) as refresh:
        freezer.move_to("2026-12-15 05:00:01+00:00")
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        refresh.assert_awaited_once()
    assert coordinator.update_interval == APPOINTMENT_SCAN_INTERVAL
    await coordinator.async_shutdown()
    assert coordinator._cancel_boundary is None


@pytest.mark.parametrize("status", ["B", "cancelled", "completed"])
async def test_old_appointments_do_not_cause_hourly_polling(hass, freezer, status):
    freezer.move_to("2026-12-14 22:00:00+00:00")
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    entry.add_to_hass(hass)
    coordinator = BloodDonorDataUpdateCoordinator(hass, Mock(), entry)
    coordinator._adjust_update_interval(
        {"appointments": [appointment("2026-12-01", status=status)]}
    )
    assert coordinator.update_interval == STANDARD_SCAN_INTERVAL
    assert coordinator._cancel_boundary is None
    await coordinator.async_shutdown()
