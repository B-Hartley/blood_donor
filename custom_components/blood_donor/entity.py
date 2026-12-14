"""Common entity identity and device metadata for Blood Donor."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .utils import provider_date, text_value

if TYPE_CHECKING:
    from .coordinator import BloodDonorDataUpdateCoordinator


class BloodDonorEntity(CoordinatorEntity["BloodDonorDataUpdateCoordinator"]):
    """An entity belonging to one validated donor account."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: BloodDonorDataUpdateCoordinator, unique_id_suffix: str
    ) -> None:
        super().__init__(coordinator)
        donor_id = coordinator.api.donor_id
        if not isinstance(donor_id, str) or not donor_id:
            raise ValueError("A validated donor identity is required")
        self._attr_unique_id = f"{donor_id}_{unique_id_suffix}"
        awards = self.account_data.get("awards")
        registration_date = provider_date(
            awards.get("registrationDate") if isinstance(awards, dict) else None
        )
        registration = registration_date.isoformat() if registration_date else "Unknown"
        blood_group = text_value(self.account_data.get("bloodGroup"), "Unknown")
        donation_type = text_value(coordinator.api.procedure_type, "Unknown")
        self._attr_device_info = {
            "identifiers": {(DOMAIN, donor_id)},
            "name": "Blood Donor",
            "manufacturer": "Blood.co.uk",
            "model": f"{donation_type} Donor ({blood_group}) since {registration}",
            "serial_number": donor_id,
        }

    @property
    def account_data(self) -> dict[str, Any]:
        """Return the last normalized snapshot, or an empty unavailable view."""
        return self.coordinator.data if isinstance(self.coordinator.data, dict) else {}

    @property
    def available(self) -> bool:
        return super().available and isinstance(self.coordinator.data, dict)

    @property
    def appointment_data_available(self) -> bool:
        """Expose usable appointments even when a malformed row made history partial."""
        return self.account_data.get("appointments_available", False) or bool(
            self.account_data.get("appointments")
        )
