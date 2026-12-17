"""Configure and reauthenticate a verified Blood Donor account."""

import logging
from collections.abc import Mapping
from typing import Any

from homeassistant import config_entries
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorType

from .api import (
    AuthenticationError,
    BloodDonorApi,
    BloodDonorError,
    InvalidResponse,
    RateLimited,
)
from .compat import vol
from .const import DOMAIN
from .coordinator import BloodDonorConfigEntry
from .utils import account_title

_LOGGER = logging.getLogger(__name__)
DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): vol.All(
            TextSelector({"type": TextSelectorType.EMAIL, "autocomplete": "username"}),
            vol.Length(min=1),
        ),
        vol.Required(CONF_PASSWORD): vol.All(
            TextSelector(
                {"type": TextSelectorType.PASSWORD, "autocomplete": "current-password"}
            ),
            vol.Length(min=1),
        ),
    }
)


class BloodDonorConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Use the provider's donor ID as a stable account identity."""

    VERSION = 1

    async def _async_validate(
        self, user_input: dict[str, Any]
    ) -> tuple[str | None, dict[str, str]]:
        api = BloodDonorApi(
            async_get_clientsession(self.hass),
            user_input[CONF_USERNAME],
            user_input[CONF_PASSWORD],
        )
        try:
            await api.login()
        except AuthenticationError:
            error = "invalid_auth"
        except RateLimited:
            error = "rate_limited"
        except InvalidResponse:
            error = "invalid_response"
        except BloodDonorError:
            error = "cannot_connect"
        except Exception:  # Unexpected library errors must not expose credentials.
            _LOGGER.error("Unexpected error validating a Blood Donor account")
            error = "unknown"
        else:
            return api.donor_id, {}
        return None, {"base": error}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Validate credentials before creating a unique config entry."""
        errors: dict[str, str] = {}
        if user_input is not None:
            donor_id, errors = await self._async_validate(user_input)
            if not errors:
                await self.async_set_unique_id(donor_id)
                self._abort_if_unique_id_configured()
                # Entries from earlier versions are upgraded lazily at setup.
                # Recognise the same login here as well, before adding a duplicate.
                for entry in self._async_current_entries():
                    if (
                        entry.unique_id is None
                        and entry.data[CONF_USERNAME].casefold()
                        == user_input[CONF_USERNAME].casefold()
                    ):
                        self.hass.config_entries.async_update_entry(
                            entry, unique_id=donor_id
                        )
                        return self.async_abort(reason="already_configured")
                return self.async_create_entry(
                    title=account_title(
                        entry.title for entry in self._async_current_entries()
                    ),
                    data=user_input,
                )
        return self.async_show_form(
            step_id="user", data_schema=DATA_SCHEMA, errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Start recovery after the provider rejects stored credentials."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Replace credentials only for the original donor account."""
        return await self._async_update_credentials(
            self._get_reauth_entry(), "reauth_confirm", user_input
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Allow a credential change before the next account refresh fails."""
        return await self._async_update_credentials(
            self._get_reconfigure_entry(), "reconfigure", user_input
        )

    async def _async_update_credentials(
        self,
        entry: BloodDonorConfigEntry,
        step_id: str,
        user_input: dict[str, Any] | None,
    ) -> config_entries.ConfigFlowResult:
        """Verify donor identity for both recovery and proactive updates."""
        errors: dict[str, str] = {}
        if user_input is not None:
            donor_id, errors = await self._async_validate(user_input)
            if not errors:
                await self.async_set_unique_id(donor_id)
                if entry.unique_id is not None:
                    self._abort_if_unique_id_mismatch()
                elif (
                    entry.data[CONF_USERNAME].casefold()
                    != user_input[CONF_USERNAME].casefold()
                ):
                    return self.async_abort(reason="unique_id_mismatch")
                if any(
                    other.entry_id != entry.entry_id and other.unique_id == donor_id
                    for other in self._async_current_entries()
                ):
                    return self.async_abort(reason="already_configured")
                return self.async_update_reload_and_abort(
                    entry,
                    unique_id=donor_id,
                    data_updates=user_input,
                    reason="reauth_successful"
                    if step_id == "reauth_confirm"
                    else "reconfigure_successful",
                )
        schema = self.add_suggested_values_to_schema(
            DATA_SCHEMA, {CONF_USERNAME: entry.data[CONF_USERNAME]}
        )
        return self.async_show_form(step_id=step_id, data_schema=schema, errors=errors)
