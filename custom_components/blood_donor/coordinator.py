"""Fetch account data and schedule appointment-aware updates."""

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import AuthenticationError, BloodDonorApi, BloodDonorError, CannotConnect
from .const import (
    APPOINTMENT_POLL_AFTER,
    APPOINTMENT_POLL_BEFORE,
    APPOINTMENT_SCAN_INTERVAL,
    DOMAIN,
    STANDARD_SCAN_INTERVAL,
)
from .utils import (
    appointment_end,
    appointment_is_active,
    appointment_start,
    normalize_account_data,
)

try:
    from homeassistant.helpers.update_coordinator import UpdateFailedUnreachable
except ImportError:  # Home Assistant 2025.1
    UpdateFailedUnreachable = UpdateFailed

_LOGGER = logging.getLogger(__name__)


class BloodDonorDataUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Keep one validated account snapshot and one cache per config entry."""

    def __init__(
        self, hass: HomeAssistant, api: BloodDonorApi, entry: ConfigEntry
    ) -> None:
        self.api = api
        self.session_cache: dict[str, dict[str, Any]] = {}
        self._cancel_boundary: Callable[[], None] | None = None
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=STANDARD_SCAN_INTERVAL,
        )

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            data = normalize_account_data(await self.api.get_data())
        except AuthenticationError:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from None
        except CannotConnect as err:
            raise UpdateFailedUnreachable(
                translation_domain=DOMAIN, translation_key=err.translation_key
            ) from None
        except BloodDonorError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key=err.translation_key
            ) from None
        except Exception:
            # HA logs unexpected exceptions with their traceback. Upstream
            # exceptions can include request URLs or personal response fields.
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="unexpected_update"
            ) from None

        awards_were_missing = self.data is not None and self.data["awards"] is None
        if data["awards"] is None and not awards_were_missing:
            _LOGGER.info("Blood Donor awards are unavailable")
        elif data["awards"] is not None and awards_were_missing:
            _LOGGER.info("Blood Donor awards recovered")
        self._adjust_update_interval(data)
        return data

    @callback
    def _adjust_update_interval(self, data: dict[str, Any]) -> None:
        """Wake at the next polling boundary even when the routine poll is later."""
        self._clear_boundary()
        if self._shutdown_requested:
            return
        now = dt_util.utcnow()
        boundaries: list[datetime] = []
        frequent = False
        for appointment in data.get("appointments", []):
            if not appointment_is_active(appointment):
                continue
            start = appointment_start(appointment)
            end = appointment_end(appointment)
            if start is None or end is None:
                continue
            window_start = start - APPOINTMENT_POLL_BEFORE
            window_end = end + APPOINTMENT_POLL_AFTER
            if window_start <= now < window_end:
                frequent = True
            boundaries.extend(
                point for point in (window_start, window_end) if point > now
            )
        self.update_interval = (
            APPOINTMENT_SCAN_INTERVAL if frequent else STANDARD_SCAN_INTERVAL
        )
        if boundaries:
            self._cancel_boundary = async_track_point_in_utc_time(
                self.hass, self._async_boundary_reached, min(boundaries)
            )

    async def _async_boundary_reached(self, _now: datetime) -> None:
        self._cancel_boundary = None
        if self._shutdown_requested:
            return
        # Adjust immediately even if the following network update fails.
        self._adjust_update_interval(self.data)
        await self.async_request_refresh()

    @callback
    def _clear_boundary(self) -> None:
        if self._cancel_boundary is not None:
            self._cancel_boundary()
            self._cancel_boundary = None

    async def async_shutdown(self) -> None:
        """Release entry-owned timers/cache, retaining Home Assistant's shared session."""
        self._clear_boundary()
        self.session_cache.clear()
        await super().async_shutdown()


type BloodDonorConfigEntry = ConfigEntry[BloodDonorDataUpdateCoordinator]
