"""Common entity identity and device metadata for Blood Donor."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .utils import AccountSnapshot, normalize_account_data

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
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, donor_id)},
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://my.blood.co.uk/",
            name="Blood Donor",
            manufacturer="NHS Blood and Transplant",
            model="Donor account",
            serial_number=None,
        )

    @property
    def account_data(self) -> AccountSnapshot:
        """Return the last normalized snapshot, or an empty unavailable view."""
        return (
            self.coordinator.data
            if isinstance(self.coordinator.data, dict)
            else normalize_account_data({})
        )

    @property
    def available(self) -> bool:
        return super().available and isinstance(self.coordinator.data, dict)

    @property
    def appointment_data_available(self) -> bool:
        """Expose usable appointments even when a malformed row made history partial."""
        return self.account_data.get("appointments_available", False) or bool(
            self.account_data.get("appointments")
        )
