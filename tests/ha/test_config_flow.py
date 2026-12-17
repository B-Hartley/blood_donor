"""Exercise real Home Assistant flow results and entry identity handling."""

from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant.common import MockConfigEntry

from custom_components.blood_donor.api import (
    AuthenticationError,
    BloodDonorError,
    CannotConnect,
    InvalidResponse,
    RateLimited,
)
from custom_components.blood_donor.const import DOMAIN

CREDENTIALS = {"username": "person@example.invalid", "password": "test-password"}


@pytest.fixture
def flow_api(hass):
    api = Mock(login=AsyncMock(return_value=True), donor_id="donor-test")
    with patch(
        "custom_components.blood_donor.config_flow.BloodDonorApi", return_value=api
    ) as client:
        yield api
        for call in client.call_args_list:
            assert call.args[0] is async_get_clientsession(hass)


@pytest.fixture(autouse=True)
def skip_entry_setup():
    with patch("custom_components.blood_donor.async_setup_entry", return_value=True):
        yield


async def start_user(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def start_reauth(hass, entry):
    entry.add_to_hass(hass)
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_REAUTH, "entry_id": entry.entry_id},
        data=entry.data,
    )


async def test_user_creates_verified_unique_entry(hass, flow_api):
    result = await start_user(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Blood Donor 1"
    assert result["data"] == CREDENTIALS
    assert result["result"].unique_id == "donor-test"
    flow_api.login.assert_awaited_once()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (AuthenticationError(), "invalid_auth"),
        (CannotConnect(), "cannot_connect"),
        (RateLimited(), "rate_limited"),
        (InvalidResponse(), "invalid_response"),
        (BloodDonorError(), "cannot_connect"),
        (RuntimeError("secret-password-token-sentinel"), "unknown"),
    ],
)
async def test_user_error_classification_and_privacy(
    hass, flow_api, caplog, error, expected
):
    flow_api.login.side_effect = error
    form = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], CREDENTIALS
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}
    assert not hass.config_entries.async_entries(DOMAIN)
    assert "secret-password-token-sentinel" not in caplog.text
    flow_api.login.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].unique_id == "donor-test"


async def test_duplicate_account_rejected_even_with_different_login(hass, flow_api):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="donor-test", data=CREDENTIALS)
    entry.add_to_hass(hass)
    form = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {**CREDENTIALS, "username": "alias@example.invalid"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_legacy_duplicate_backfills_identity(hass, flow_api):
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    entry.add_to_hass(hass)
    form = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], CREDENTIALS
    )
    assert result["reason"] == "already_configured"
    assert entry.unique_id == "donor-test"


async def test_distinct_account_can_be_added(hass, flow_api):
    MockConfigEntry(
        domain=DOMAIN,
        title="Blood Donor 1",
        data={**CREDENTIALS, "username": "other@example.invalid"},
    ).add_to_hass(hass)
    form = await start_user(hass)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], CREDENTIALS
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Blood Donor 2"


@pytest.mark.parametrize("legacy", [False, True])
async def test_reauth_updates_original_entry_and_reloads(hass, flow_api, legacy):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=None if legacy else "donor-test", data=CREDENTIALS
    )
    form = await start_reauth(hass, entry)
    assert form["type"] is FlowResultType.FORM
    assert form["step_id"] == "reauth_confirm"
    updated = {**CREDENTIALS, "password": "new-test-password"}
    with patch.object(hass.config_entries, "async_reload", return_value=True) as reload:
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], updated
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data == updated
    assert entry.unique_id == "donor-test"
    reload.assert_awaited_once_with(entry.entry_id)


async def test_reauth_errors_allow_correction(hass, flow_api):
    entry = MockConfigEntry(domain=DOMAIN, unique_id="donor-test", data=CREDENTIALS)
    form = await start_reauth(hass, entry)
    flow_api.login.side_effect = AuthenticationError()
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], CREDENTIALS
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["errors"] == {"base": "invalid_auth"}
    assert entry.data == CREDENTIALS


@pytest.mark.parametrize("legacy", [False, True])
async def test_reauth_rejects_switch_to_another_account(hass, flow_api, legacy):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=None if legacy else "original-donor", data=CREDENTIALS
    )
    form = await start_reauth(hass, entry)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {**CREDENTIALS, "username": "different@example.invalid"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"
    assert entry.data == CREDENTIALS


async def test_legacy_reauth_rejects_conflict_with_other_entry(hass, flow_api):
    MockConfigEntry(
        domain=DOMAIN, unique_id="donor-test", data=CREDENTIALS
    ).add_to_hass(hass)
    entry = MockConfigEntry(domain=DOMAIN, data=CREDENTIALS)
    form = await start_reauth(hass, entry)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], CREDENTIALS
    )
    assert result["reason"] == "already_configured"
    assert entry.unique_id is None


@pytest.mark.parametrize("legacy", [False, True])
async def test_reconfigure_preserves_identity_through_failed_login(
    hass, flow_api, legacy
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=CREDENTIALS,
        title="Household",
        unique_id=None if legacy else "donor-test",
    )
    entry.add_to_hass(hass)
    form = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    assert form["step_id"] == "reconfigure"
    assert CREDENTIALS["password"] not in str(form)
    flow_api.login.side_effect = AuthenticationError()
    failed = await hass.config_entries.flow.async_configure(
        form["flow_id"], CREDENTIALS
    )
    assert failed["errors"] == {"base": "invalid_auth"}
    assert entry.data == CREDENTIALS
    flow_api.login.side_effect = None
    updated = {
        "username": CREDENTIALS["username"] if legacy else "new@example.invalid",
        "password": "changed",
    }
    with patch.object(hass.config_entries, "async_reload", return_value=True) as reload:
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], updated
        )
        await hass.async_block_till_done()
    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == "donor-test"
    assert entry.title == "Household"
    assert entry.data == updated
    reload.assert_awaited_once_with(entry.entry_id)


@pytest.mark.parametrize("legacy", [False, True])
async def test_reconfigure_cannot_switch_account(hass, flow_api, legacy):
    entry = MockConfigEntry(
        domain=DOMAIN, data=CREDENTIALS, unique_id=None if legacy else "original"
    )
    entry.add_to_hass(hass)
    form = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "reconfigure", "entry_id": entry.entry_id}
    )
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {**CREDENTIALS, "username": "different@example.invalid"}
    )
    assert result["reason"] == "unique_id_mismatch"
    assert entry.data == CREDENTIALS
