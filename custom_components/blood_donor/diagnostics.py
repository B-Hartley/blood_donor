"""Expose operational status only, even for a failed or unloaded entry."""

from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from .coordinator import BloodDonorConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BloodDonorConfigEntry
) -> dict[str, Any]:
    """Avoid account fields, raw errors, clocks and appointment-dependent timers."""
    diagnostics = {
        "entry_state": entry.state.name.lower(),
        "entry_version": entry.version,
    }
    if entry.state is ConfigEntryState.LOADED:
        coordinator = entry.runtime_data
        diagnostics["last_update_success"] = coordinator.last_update_success
        if coordinator.last_update_success:
            diagnostics["awards_available"] = coordinator.data["awards"] is not None
            diagnostics["appointments_complete"] = coordinator.data[
                "appointments_available"
            ]
    return diagnostics
