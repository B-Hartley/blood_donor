"""Sensors for normalized Blood Donor account data."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import BloodDonorEntity
from .utils import (
    appointment_details,
    appointment_start,
    get_next_appointment,
    number_value,
    provider_date,
    text_value,
    upcoming_appointments,
)

if TYPE_CHECKING:
    from .coordinator import BloodDonorConfigEntry, BloodDonorDataUpdateCoordinator

# Read-only entities share the coordinator's account refresh.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BloodDonorConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Create sensors after the coordinator's first successful refresh."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            BloodDonorNextAppointmentSensor(coordinator),
            BloodDonorDonationCreditSensor(coordinator),
            BloodDonorTotalAppointmentsSensor(coordinator),
            BloodDonorAwardStateSensor(coordinator),
            BloodDonorTotalAwardsSensor(coordinator),
            BloodDonorNextMilestoneSensor(coordinator),
        ]
    )


class BloodDonorBaseSensor(BloodDonorEntity, SensorEntity):
    """A donor sensor with the existing stable entity identity."""

    _unique_id_suffix: str

    def __init__(self, coordinator: BloodDonorDataUpdateCoordinator) -> None:
        super().__init__(coordinator, self._unique_id_suffix)


class BloodDonorNextAppointmentSensor(BloodDonorBaseSensor):
    """The UK calendar date of the current or next appointment."""

    _attr_name = "Next Appointment"
    _attr_icon = "mdi:calendar-clock"
    _attr_device_class = SensorDeviceClass.DATE
    _unique_id_suffix = "next_appointment"

    @property
    def available(self) -> bool:
        return super().available and self.appointment_data_available

    @property
    def native_value(self) -> date | None:
        appointment = get_next_appointment(self.account_data.get("appointments"))
        start = appointment_start(appointment) if appointment else None
        return start.date() if start else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attributes: dict[str, Any] = {}
        eligibility = self.account_data.get("eligibility")
        eligible_date = provider_date(
            eligibility.get("nextPossibleAppointmentDate")
            if isinstance(eligibility, dict)
            else None
        )
        if eligible_date:
            attributes["next_possible_appointment"] = eligible_date.isoformat()
        appointment = get_next_appointment(self.account_data.get("appointments"))
        start = appointment_start(appointment) if appointment else None
        if appointment is None or start is None:
            return {**attributes, "appointments": []}
        return {
            **attributes,
            **appointment_details(appointment),
            "time": start.strftime("%I:%M %p").lstrip("0"),
            "date_str": start.date().isoformat(),
        }


class BloodDonorDonationCreditSensor(BloodDonorBaseSensor):
    """The provider's donation credit count."""

    _attr_name = "Donation Credit"
    _attr_icon = "mdi:counter"
    _attr_native_unit_of_measurement = "units"
    _unique_id_suffix = "donation_credit"

    @property
    def native_value(self) -> int | float | None:
        return number_value(self.account_data.get("donationCredit"))


class BloodDonorTotalAppointmentsSensor(BloodDonorBaseSensor):
    """The number of current and future appointments, when the list is complete."""

    _attr_name = "Upcoming Appointments"
    _attr_icon = "mdi:calendar-multiple"
    _unique_id_suffix = "total_appointments"

    @property
    def available(self) -> bool:
        return super().available and self.appointment_data_available

    @property
    def native_value(self) -> int | None:
        if not self.account_data.get("appointments_available", False):
            return None
        return len(upcoming_appointments(self.account_data.get("appointments")))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        appointments = upcoming_appointments(self.account_data.get("appointments"))
        details = []
        for appointment in appointments:
            start = appointment_start(appointment)
            if start is None:
                continue
            fields = appointment_details(appointment)
            details.append(
                {
                    "date": start.date().isoformat(),
                    "time": start.strftime("%H%M"),
                    "venue": fields["venue"],
                    "procedure": fields["procedure"],
                }
            )
        attributes = {"all_appointments": details}
        if not details:
            attributes["appointments"] = []  # Preserve the old empty-list attribute.
        return attributes


class BloodDonorAwardBaseSensor(BloodDonorBaseSensor):
    """Awards fail independently of the account and appointment fields."""

    @property
    def awards_data(self) -> dict[str, Any] | None:
        awards = self.account_data.get("awards")
        return awards if isinstance(awards, dict) else None

    @property
    def available(self) -> bool:
        return super().available and self.awards_data is not None


class BloodDonorAwardStateSensor(BloodDonorAwardBaseSensor):
    """The provider's current award state."""

    _attr_name = "Award State"
    _attr_icon = "mdi:trophy"
    _unique_id_suffix = "award_state"

    @property
    def native_value(self) -> str | None:
        return text_value((self.awards_data or {}).get("awardState")) or None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        awards = self.awards_data
        if awards is None:
            return {}
        achieved = []
        for award in awards.get("awards", []):
            if award.get("isAchieved") is not True:
                continue
            awarded_date = provider_date(award.get("awardedDate"))
            achieved.append(
                {
                    "title": award.get("title"),
                    "credit_criteria": award.get("creditCriteria"),
                    "awarded_date": awarded_date.strftime("%d %b %Y")
                    if awarded_date
                    else None,
                }
            )
        achieved.sort(
            key=lambda award: (
                award["credit_criteria"] if award["credit_criteria"] is not None else -1
            ),
            reverse=True,
        )
        show_as_achievement = awards.get("showAsAchievement")
        return {
            "show_as_achievement": show_as_achievement
            if isinstance(show_as_achievement, bool)
            else None,
            "achieved_awards": achieved,
            "total_credits": awards.get("totalCredits"),
        }


class BloodDonorTotalAwardsSensor(BloodDonorAwardBaseSensor):
    """The number of awards, without substituting zero for unknown data."""

    _attr_name = "Total Awards"
    _attr_icon = "mdi:medal"
    _unique_id_suffix = "total_awards"

    @property
    def native_value(self) -> int | None:
        return number_value((self.awards_data or {}).get("totalAwards"), integer=True)


class BloodDonorNextMilestoneSensor(BloodDonorAwardBaseSensor):
    """The next milestone only when credits and the milestone list are known."""

    _attr_name = "Next Milestone"
    _attr_icon = "mdi:flag-checkered"
    _unique_id_suffix = "next_milestone"

    def _milestone(self) -> dict[str, Any] | None:
        awards = self.awards_data
        if not awards or not awards.get("_awards_complete") or not awards.get("awards"):
            return None
        credits = awards.get("totalCredits")
        if credits is None:
            return None
        for award in sorted(awards["awards"], key=lambda item: item["creditCriteria"]):
            target = award["creditCriteria"]
            if target > credits:
                return {
                    "next_milestone_credits": target,
                    "next_milestone_title": award["title"],
                    "current_credits": credits,
                    "credits_needed": target - credits,
                    "progress_percentage": min(100, round(credits / target * 100)),
                }
        return {
            "next_milestone_credits": None,
            "next_milestone_title": "All milestones achieved",
            "current_credits": credits,
            "credits_needed": 0,
            "progress_percentage": 100,
        }

    @property
    def native_value(self) -> str | None:
        milestone = self._milestone()
        return milestone["next_milestone_title"] if milestone else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self._milestone() or {}
