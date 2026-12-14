"""The Blood Donor integration."""

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .api import BloodDonorApi
from .const import DOMAIN, PLATFORMS
from .coordinator import BloodDonorConfigEntry, BloodDonorDataUpdateCoordinator
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register actions independently of account availability."""
    await async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BloodDonorConfigEntry) -> bool:
    """Validate an account, backfill its identity, and create its entities."""
    api = BloodDonorApi(
        async_get_clientsession(hass),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    coordinator = BloodDonorDataUpdateCoordinator(hass, api, entry)
    try:
        await coordinator.async_config_entry_first_refresh()

        # Version 1 entries did not have a unique ID. Backfill only after the
        # provider has validated the identity; never rename registered entities.
        if entry.unique_id is not None and entry.unique_id != api.donor_id:
            raise ConfigEntryAuthFailed("Sign in with the original donor account")
        if any(
            other.entry_id != entry.entry_id and other.unique_id == api.donor_id
            for other in hass.config_entries.async_entries(DOMAIN)
        ):
            raise ConfigEntryError(
                "This donor account is already configured in another entry"
            )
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
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
