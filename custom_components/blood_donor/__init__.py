"""The Blood Donor integration."""

import logging

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import BloodDonorApi
from .booking_journal import BookingJournal
from .const import DOMAIN, PLATFORMS
from .coordinator import BloodDonorConfigEntry, BloodDonorDataUpdateCoordinator
from .services import async_setup_services
from .utils import account_title

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
_LOGGER = logging.getLogger(__name__)


def _booking_journal(
    hass: HomeAssistant, entry: BloodDonorConfigEntry
) -> BookingJournal:
    """Keep the safety record scoped to one config entry."""
    return BookingJournal(
        hass, hass.config.path(".storage", f"{DOMAIN}.{entry.entry_id}.booking_guard")
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register actions independently of account availability."""
    await async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BloodDonorConfigEntry) -> bool:
    """Validate an account, backfill its identity, and create its entities."""
    # HA includes entry titles in setup errors. Replace only our old default.
    if entry.title == entry.data[CONF_USERNAME]:
        entries = hass.config_entries.async_entries(DOMAIN)
        hass.config_entries.async_update_entry(
            entry, title=account_title(other.title for other in entries)
        )
    api = BloodDonorApi(
        async_get_clientsession(hass),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        journal=_booking_journal(hass, entry),
    )
    coordinator = BloodDonorDataUpdateCoordinator(hass, api, entry)
    try:
        await coordinator.async_config_entry_first_refresh()

        # Version 1 entries did not have a unique ID. Backfill only after the
        # provider has validated the identity; never rename registered entities.
        if entry.unique_id is not None and entry.unique_id != api.donor_id:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="different_account"
            )
        if any(
            other.entry_id != entry.entry_id and other.unique_id == api.donor_id
            for other in hass.config_entries.async_entries(DOMAIN)
        ):
            ir.async_create_issue(
                hass,
                DOMAIN,
                f"duplicate_account_{entry.entry_id}",
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="duplicate_account",
            )
            raise ConfigEntryError(
                translation_domain=DOMAIN, translation_key="duplicate_account"
            )
        ir.async_delete_issue(hass, DOMAIN, f"duplicate_account_{entry.entry_id}")
        if entry.unique_id is None:
            hass.config_entries.async_update_entry(entry, unique_id=api.donor_id)

        entry.runtime_data = coordinator
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        # HA 2025.1 does not run unload callbacks for every unexpected setup
        # failure/cancellation. Shutdown is idempotent on newer HA as well.
        await coordinator.async_shutdown()
        raise
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BloodDonorConfigEntry) -> bool:
    """Unload entities; the config entry owns coordinator shutdown callbacks."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.api.async_stop_bookings()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: BloodDonorConfigEntry) -> None:
    """Remove entry-owned local metadata only on explicit removal."""
    ir.async_delete_issue(hass, DOMAIN, f"duplicate_account_{entry.entry_id}")
    try:
        await _booking_journal(hass, entry).async_remove()
    except OSError:
        _LOGGER.warning("Blood Donor booking safety record could not be removed")
