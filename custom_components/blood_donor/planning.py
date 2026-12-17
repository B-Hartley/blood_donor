"""Shared planning constraints for search and final booking preflight."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .utils import (
    PROVIDER_TIME_ZONE,
    appointment_is_cancelled,
    appointment_start,
    provider_date,
    text_value,
)


def last_completed_donation(data: Mapping[str, object], now: datetime) -> date | None:
    """Return known completed history; a past booking is not evidence of donation."""
    appointments = data.get("appointments")
    if data.get("appointments_available") is False or not isinstance(
        appointments, list
    ):
        return None
    dates = []
    for appointment in appointments:
        if not isinstance(appointment, dict):
            return None
        start = appointment_start(appointment)
        if start is None:
            return None
        if start > now or appointment_is_cancelled(appointment):
            continue
        # The provider's abbreviated status meanings are undocumented. Do not
        # guess that "C" means completed, or infer completion from a past date.
        completed = any(
            text_value(appointment.get(key)).lower() in {"completed", "donated"}
            for key in ("status", "statusDescription", "appointmentStatus")
        )
        if not completed:
            return None
        dates.append(start.date())
    return max(dates) if dates else None


@dataclass(frozen=True)
class PlanningConstraints:
    """Known bounds and explicit gaps in a planner's information."""

    earliest_date: date
    provider_earliest_date: date | None
    last_donation_date: date | None
    warnings: tuple[str, ...]

    @property
    def automatic_booking_allowed(self) -> bool:
        return not self.warnings


def planning_constraints(
    data: Mapping[str, object], now: datetime, spacing: int
) -> PlanningConstraints:
    """Combine provider eligibility and personal spacing without inventing either."""
    eligibility = data.get("eligibility")
    provider_earliest = (
        provider_date(eligibility.get("nextPossibleAppointmentDate"))
        if isinstance(eligibility, dict)
        else None
    )
    last_donation = last_completed_donation(data, now)
    earliest = now.astimezone(PROVIDER_TIME_ZONE).date()
    warnings = []
    if provider_earliest is None:
        warnings.append(
            "Provider eligibility is unknown. Check blood.co.uk before booking."
        )
    else:
        earliest = max(earliest, provider_earliest)
    if spacing:
        if last_donation is None:
            warnings.append(
                "Completed donation history is unknown; the personal spacing preference cannot be checked."
            )
        else:
            earliest = max(earliest, last_donation + timedelta(days=spacing))
    return PlanningConstraints(
        earliest, provider_earliest, last_donation, tuple(warnings)
    )
