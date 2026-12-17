"""Integration boundaries: real Home Assistant entries, states, and shutdown."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.setup import async_setup_component
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant.components.diagnostics import get_diagnostics_for_config_entry

from custom_components.blood_donor.api import (
    AuthenticationError,
    CannotConnect,
    InvalidResponse,
)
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
def setup_api(hass):
    api = Mock(
        donor_id="donor-test",
        procedure_type="WB",
        get_data=AsyncMock(return_value=ACCOUNT),
        async_stop_bookings=AsyncMock(),
    )
    with patch(
        "custom_components.blood_donor.BloodDonorApi", return_value=api
    ) as client:
        yield api
        for call in client.call_args_list:
            assert call.args[0] is async_get_clientsession(hass)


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
    registry = ir.async_get(hass)
    issue_id = f"duplicate_account_{entry.entry_id}"
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue.translation_key == "duplicate_account"
    assert not issue.translation_placeholders
    await hass.config_entries.async_remove(entry.entry_id)
    assert registry.async_get_issue(DOMAIN, issue_id) is None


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


@pytest.mark.parametrize(
    ("previous", "expected"),
    [(CREDENTIALS["username"], "Blood Donor 1"), ("Personal label", "Personal label")],
)
async def test_upgrade_keeps_custom_titles_and_minimizes_device_data(
    hass, setup_api, previous, expected
):
    setup_api.get_data.return_value = {
        **ACCOUNT,
        "bloodGroup": "PRIVATE",
        "awards": {"registrationDate": "2002-03-04"},
    }
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS, title=previous)
    entry.add_to_hass(hass)
    previous_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "donor-test")},
        model="PRIVATE",
        serial_number="donor-test",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.title == expected
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, "donor-test"), entry.entry_id
    )
    assert device.id == previous_device.id
    assert device.model == "Donor account"
    assert device.serial_number is None
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.title == expected


async def test_account_and_partial_outages_log_only_transitions(
    hass, setup_api, caplog
):
    """Check actual registry states through repeated failures and recovery."""

    caplog.set_level("INFO", logger="custom_components.blood_donor.coordinator")
    healthy = {**ACCOUNT, "awards": {"totalAwards": 2}}
    setup_api.get_data.return_value = healthy
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)

    def unavailable():
        return {
            entity.unique_id
            for entity in entities
            if hass.states.get(entity.entity_id).state == STATE_UNAVAILABLE
        }

    assert len(entities) == 7
    assert unavailable() == set()
    coordinator = entry.runtime_data
    for result in [
        CannotConnect(),
        CannotConnect(),
        ACCOUNT,
        ACCOUNT,
        healthy,
        healthy,
    ]:
        setup_api.get_data.side_effect = [result]
        await coordinator.async_refresh()
        if isinstance(result, CannotConnect):
            assert len(unavailable()) == 7
        elif result is ACCOUNT:
            assert unavailable() == {
                "donor-test_total_awards",
                "donor-test_award_state",
                "donor-test_next_milestone",
            }
        else:
            assert unavailable() == set()
    assert caplog.text.count("blood_donor is unavailable") == 1
    assert caplog.text.count("Fetching blood_donor data recovered") == 1
    assert caplog.text.count("Blood Donor awards are unavailable") == 1
    assert caplog.text.count("Blood Donor awards recovered") == 1


async def test_refresh_action_does_not_expose_upstream_exceptions(
    hass, setup_api, caplog
):
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    caplog.set_level("DEBUG", logger="custom_components.blood_donor.coordinator")
    for error in (RuntimeError("PRIVATE_REQUEST_URL"), InvalidResponse()):
        setup_api.get_data.side_effect = error
        with pytest.raises(HomeAssistantError, match="unavailable after refresh"):
            await hass.services.async_call(DOMAIN, "refresh", {}, blocking=True)
        assert not entry.runtime_data.last_update_success
        assert "PRIVATE_REQUEST_URL" not in caplog.text


async def test_remove_entry_clears_only_its_own_booking_guard(hass, setup_api):
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    path = Path(
        hass.config.path(".storage", f"{DOMAIN}.{entry.entry_id}.booking_guard")
    )
    await hass.async_add_executor_job(path.parent.mkdir, 0o700, True, True)
    other = path.with_name("blood_donor.other.booking_guard")
    for guard in (path, other):
        await hass.async_add_executor_job(guard.write_text, "{}")
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not path.exists()
    assert other.exists()


async def test_expired_login_starts_one_reauth_for_loaded_entry(hass, setup_api):
    """Runtime authentication failures must open a repair for this account."""
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS, unique_id="donor-test")
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    setup_api.get_data.side_effect = AuthenticationError()
    for _ in range(2):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    assert not entry.runtime_data.last_update_success
    (flow,) = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert flow["context"]["source"] == "reauth"
    assert flow["context"]["entry_id"] == entry.entry_id
    assert flow["step_id"] == "reauth_confirm"
    hass.config_entries.flow.async_abort(flow["flow_id"])


async def test_translated_entities_after_platform_setup(hass, setup_api):
    """Check frontend metadata, rendered units and dates on registered entities."""
    setup_api.get_data.return_value = {
        **ACCOUNT,
        "appointments": [appointment("2099-07-01")],
    }
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    states = {
        entity.translation_key: hass.states.get(entity.entity_id) for entity in entities
    }
    icons = Path(__file__).parents[2] / "custom_components/blood_donor/icons.json"
    metadata = json.loads(icons.read_text(encoding="utf-8"))["entity"]
    assert len(entities) == len(states) == 7
    for entity in entities:
        assert entity.translation_key in metadata[entity.domain]
    assert states["next_appointment"].state == "2099-07-01"
    assert states["donation_credit"].attributes["unit_of_measurement"] == "units"
    assert (
        states["appointments"].attributes["friendly_name"] == "Blood Donor Appointments"
    )
    assert (
        states["total_awards"].attributes["friendly_name"] == "Blood Donor Total Awards"
    )


async def test_diagnostics_allowlist_across_lifecycle(hass, hass_client, setup_api):
    """Check the data HA actually serves, including failure and unload."""
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS, title="PRIVATE_TITLE")
    entry.add_to_hass(hass)
    setup_api.get_data.return_value = {
        **ACCOUNT,
        "appointments": [appointment("2099-07-01")],
        "awards": {"awardState": "PRIVATE"},
    }
    assert await hass.config_entries.async_setup(entry.entry_id)
    entry.runtime_data.session_cache["PRIVATE"] = {"venue_id": "PRIVATE"}
    base = {"entry_version": entry.version, "entry_state": "loaded"}
    assert await get_diagnostics_for_config_entry(hass, hass_client, entry) == {
        **base,
        "last_update_success": True,
        "appointments_complete": True,
        "awards_available": True,
    }
    setup_api.get_data.assert_awaited_once()
    setup_api.get_data.side_effect = RuntimeError("PRIVATE")
    await entry.runtime_data.async_refresh()
    assert await get_diagnostics_for_config_entry(hass, hass_client, entry) == {
        **base,
        "last_update_success": False,
    }
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await get_diagnostics_for_config_entry(hass, hass_client, entry) == {
        **base,
        "entry_state": "not_loaded",
    }
