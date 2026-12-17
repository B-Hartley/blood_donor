"""The donor's appointments in Home Assistant Calendar."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import BloodDonorEntity
from .utils import (
    PROVIDER_TIME_ZONE,
    appointment_details,
    appointment_end,
    appointment_is_cancelled,
    appointment_start,
    get_next_appointment,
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
    """Create the calendar after the coordinator's first successful refresh."""
    async_add_entities([BloodDonorCalendar(entry.runtime_data)])


class BloodDonorCalendar(BloodDonorEntity, CalendarEntity):
    """A calendar of existing appointments; it never creates or cancels bookings."""

    _attr_translation_key = "appointments"

    def __init__(self, coordinator: BloodDonorDataUpdateCoordinator) -> None:
        super().__init__(coordinator, "calendar")

    @property
    def available(self) -> bool:
        return super().available and self.appointment_data_available

    @property
    def event(self) -> CalendarEvent | None:
        if not self.available:
            return None
        appointment = get_next_appointment(self.account_data.get("appointments"))
        return self._appointment_to_event(appointment) if appointment else None

    async def async_get_events(
        self, hass: HomeAssistant, start_date: datetime, end_date: datetime
    ) -> list[CalendarEvent]:
        """Return ordered events overlapping the requested half-open time range."""
        if not self.available:
            return []
        if start_date.tzinfo is None:
            start_date = start_date.replace(tzinfo=PROVIDER_TIME_ZONE)
        if end_date.tzinfo is None:
            end_date = end_date.replace(tzinfo=PROVIDER_TIME_ZONE)
        events = []
        for appointment in self.account_data.get("appointments", []):
            event = self._appointment_to_event(appointment)
            if event and start_date < event.end and event.start < end_date:
                events.append(event)
        return sorted(events, key=lambda event: event.start)

    def _appointment_to_event(
        self, appointment: dict[str, Any]
    ) -> CalendarEvent | None:
        """Convert one usable record, keeping the existing event identifier format."""
        if appointment_is_cancelled(appointment):
            return None
        start = appointment_start(appointment)
        end = appointment_end(appointment)
        if start is None or end is None:
            return None
        details = appointment_details(appointment)
        procedure = details["procedure"]
        summary = (
            procedure
            if procedure.lower().endswith("donation")
            else f"{procedure} Donation"
        )
        address = ", ".join(
            value for value in (details["address"], details["postcode"]) if value
        )
        description = (
            f"Procedure: {procedure}\nVenue: {details['venue']}\nAddress: {address}"
        )
        appointment_id = appointment.get("appointmentId")
        if (
            isinstance(appointment_id, (str, int))
            and not isinstance(appointment_id, bool)
            and str(appointment_id)
        ):
            uid = str(appointment_id)
        else:
            session_id = appointment["session"].get("sessionId", "")
            uid = f"{session_id}_{start.date().isoformat()}_{start.strftime('%H%M')}"
        return CalendarEvent(
            summary=summary,
            start=start,
            end=end,
            description=description,
            location=details["venue"],
            uid=uid,
        )
