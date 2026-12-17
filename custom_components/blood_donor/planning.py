"""Shared planning constraints for search and final booking preflight."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from .utils import (
    PROVIDER_TIME_ZONE,
    appointment_is_active,
    appointment_is_cancelled,
    appointment_start,
    provider_date,
    text_value,
    upcoming_appointments,
)


def has_booking_capacity(
    data: Mapping[str, object], now: datetime, limit: int
) -> bool:
    """Only use a complete, normalized account snapshot for the booking cap."""
    return data.get("appointments_available") is True and len(
        upcoming_appointments(data.get("appointments"), now)
    ) < limit


def _completed(appointment: dict[str, object]) -> bool:
    """Require explicit completion. A short status code alone is ambiguous."""
    flag = appointment.get("isCompleted")
    if isinstance(flag, bool):
        return flag
    return any(
        text_value(appointment.get(key)).lower() in {"completed", "donated"}
        for key in ("status", "statusDescription", "appointmentStatus")
    )


def _appointment_dates(
    data: Mapping[str, object], now: datetime
) -> tuple[date | None, date | None]:
    """Keep completed history separate from the latest scheduled appointment."""
    appointments = data.get("appointments")
    if data.get("appointments_available") is False or not isinstance(
        appointments, list
    ):
        return None, None
    completed: list[date] = []
    upcoming: list[date] = []
    uncertain: list[date] = []
    for item in appointments:
        if not isinstance(item, dict) or (start := appointment_start(item)) is None:
            return None, None
        if appointment_is_cancelled(item):
            continue
        if start > now:
            if appointment_is_active(item):
                upcoming.append(start.date())
        elif _completed(item):
            completed.append(start.date())
        else:
            uncertain.append(start.date())
    last = max(completed, default=None)
    if last and max(uncertain, default=date.min) > last:
        last = None
    return last, max(upcoming, default=None)


def last_completed_donation(data: Mapping[str, object], now: datetime) -> date | None:
    """Never present a scheduled appointment as a donation."""
    return _appointment_dates(data, now)[0]


@dataclass(frozen=True)
class PlanningConstraints:
    """Known bounds and explicit gaps in a planner's information."""

    earliest_date: date
    provider_earliest_date: date | None
    last_donation_date: date | None
    spacing_from_date: date | None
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
    last_donation, upcoming = _appointment_dates(data, now)
    # A future booking is later than every possible past donation. Counting
    # from it preserves the full interval even if history is unavailable.
    spacing_from = upcoming or last_donation
    earliest = now.astimezone(PROVIDER_TIME_ZONE).date()
    warnings = []
    if provider_earliest is None:
        warnings.append(
            "Provider eligibility is unknown. Check blood.co.uk before booking."
        )
    else:
        earliest = max(earliest, provider_earliest)
    if spacing:
        if spacing_from is None:
            warnings.append(
                "Completed donation history is unknown; the personal spacing preference cannot be checked."
            )
        else:
            earliest = max(earliest, spacing_from + timedelta(days=spacing))
    return PlanningConstraints(
        earliest,
        provider_earliest,
        last_donation,
        spacing_from if spacing else None,
        tuple(warnings),
    )
