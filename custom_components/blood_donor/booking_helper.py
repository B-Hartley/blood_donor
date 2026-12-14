"""Find an appointment using explicit consent and verified planning constraints."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .service_helpers import (
    async_api_call,
    async_refresh_after_booking,
    async_refresh_checked,
    async_resolve_entry,
    booking_response,
    finite_number,
    non_empty_string,
    normalize_time,
    notify_result,
    provider_date,
    provider_time,
    raise_for_unconsumed_booking_failure,
    safe_text,
)
from .utils import (
    PROVIDER_TIME_ZONE,
    appointment_is_cancelled,
    appointment_start,
)
from .utils import provider_date as account_date

SERVICE_BOOKING_HELPER = "booking_helper"
DAYS_OF_WEEK = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


def _provider_now() -> datetime:
    """Use the provider's calendar day and a fresh clock at each decision."""
    return dt_util.utcnow().astimezone(PROVIDER_TIME_ZONE)


def validate_day_of_week(value: Any) -> str:
    """Validate a weekday without including untrusted input in an error."""
    if isinstance(value, str) and value.lower() in DAYS_OF_WEEK:
        return value.lower()
    raise vol.Invalid("expected a weekday name")


def validate_auto_book(value: Any) -> bool:
    """Accept explicit boolean forms; reject arbitrary truthy numeric values."""
    if isinstance(value, str) or isinstance(value, bool):
        return cv.boolean(value)
    if isinstance(value, (int, float)) and value in (0, 1):
        return cv.boolean(value)
    raise vol.Invalid("auto_book must be an explicit boolean")


def validate_spacing(value: Any) -> int:
    """The spacing preference is a bounded whole number, not a clinical rule."""
    result = finite_number(value, 365)
    if not result.is_integer():
        raise vol.Invalid("minimum spacing must be a whole number of days")
    return int(result)


def _one_date_mode(data: dict[str, Any]) -> dict[str, Any]:
    if ("target_date" in data) == ("target_day_of_week" in data):
        raise vol.Invalid("provide exactly one of target_date or target_day_of_week")
    return data


SERVICE_SCHEMA_BOOKING_HELPER = vol.All(
    vol.Schema(
        {
            vol.Optional("config_entry_id"): non_empty_string,
            vol.Required("venue_id"): non_empty_string,
            vol.Optional("target_date"): cv.date,
            vol.Optional("target_day_of_week"): validate_day_of_week,
            vol.Optional("target_time", default="12:55"): normalize_time,
            vol.Optional("tolerance_hours", default=2.0): lambda value: finite_number(
                value, 12
            ),
            vol.Optional("procedure_code", default=""): cv.string,
            vol.Optional("auto_book", default=False): validate_auto_book,
            vol.Optional(
                "min_days_from_last_appointment", default=14
            ): validate_spacing,
        },
        extra=vol.PREVENT_EXTRA,
    ),
    _one_date_mode,
)


def last_completed_donation(data: dict[str, Any], now: datetime) -> date | None:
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
            safe_text(appointment.get(key)).lower() in {"completed", "donated"}
            for key in ("status", "statusDescription", "appointmentStatus")
        )
        if not completed:
            return None
        dates.append(start.date())
    return max(dates) if dates else None


async def get_last_donation_date(hass: HomeAssistant, coordinator: Any) -> date | None:
    """Compatibility helper: never fabricate history after a missing or failed read."""
    if not coordinator.data or not coordinator.last_update_success:
        try:
            await coordinator.async_refresh()
        except Exception:
            return None
    if not coordinator.last_update_success or not isinstance(coordinator.data, dict):
        return None
    return last_completed_donation(coordinator.data, _provider_now())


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
    data: dict[str, Any], now: datetime, spacing: int
) -> PlanningConstraints:
    """Combine provider eligibility and personal spacing without inventing either."""
    eligibility = data.get("eligibility")
    provider_earliest = (
        account_date(eligibility.get("nextPossibleAppointmentDate"))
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


def resolve_target_date(data: dict[str, Any], earliest: date) -> date:
    """Use an explicit date exactly, or compute the next preferred weekday."""
    if "target_date" in data:
        target = data["target_date"]
        if target < earliest:
            raise ServiceValidationError(
                "The requested date is before the provider eligibility or personal spacing date"
            )
        return target
    day = DAYS_OF_WEEK[data["target_day_of_week"]]
    return earliest + timedelta(days=(day - earliest.weekday()) % 7)


def candidate_sessions(
    sessions: list[dict[str, Any]], target: date
) -> list[dict[str, str]]:
    """Select usable sessions with reported capacity on the exact requested date."""
    result = []
    for session in sessions:
        if not isinstance(session, dict):
            continue
        session_id = safe_text(session.get("sessionId"))
        session_date = account_date(session.get("sessionDate"))
        periods = session.get("periods")
        if not session_id or session_date != target or not isinstance(periods, list):
            continue
        if any(_has_capacity(period) for period in periods):
            result.append(
                {"session_id": session_id, "session_date": provider_date(session_date)}
            )
    return result


def _has_capacity(period: Any) -> bool:
    if not isinstance(period, dict):
        return False
    try:
        count = finite_number(period.get("availableSlots"), 100000)
    except vol.Invalid:
        return False
    return count > 0 and count.is_integer()


def select_best_slot(
    session_slots: list[tuple[dict[str, str], list[dict[str, Any]]]],
    *,
    target_date: date,
    target_time: str,
    tolerance_hours: float,
    now: datetime,
    procedure_code: str,
    venue_id: str,
) -> dict[str, Any] | None:
    """Choose the nearest valid slot, with deterministic ties and no I/O."""
    desired = datetime.combine(
        target_date, time.fromisoformat(target_time), PROVIDER_TIME_ZONE
    )
    candidates = []
    for session, slots in session_slots:
        for slot in slots:
            candidate = _slot_candidate(session, slot, desired, now, procedure_code)
            if candidate is None or candidate[0] > tolerance_hours * 3600:
                continue
            candidates.append(candidate)
    if not candidates:
        return None
    difference, start, session_id, session_date, slot = min(
        candidates, key=lambda item: item[:3]
    )
    return {
        "date": target_date.isoformat(),
        "day_of_week": target_date.strftime("%A"),
        "time": start.strftime("%H:%M"),
        "venue_id": venue_id,
        "procedure": safe_text(slot.get("procedureDescription")),
        "procedure_code": safe_text(slot.get("procedureCode")) or procedure_code,
        "session_id": session_id,
        "session_date": session_date,
        "session_time": provider_time(start.time()),
        "time_difference": f"{difference / 3600:.1f}",
    }


def _slot_candidate(
    session: dict[str, str],
    slot: Any,
    desired: datetime,
    now: datetime,
    procedure_code: str,
) -> tuple[float, datetime, str, str, dict[str, Any]] | None:
    if not isinstance(slot, dict):
        return None
    slot_procedure = safe_text(slot.get("procedureCode"))
    if procedure_code and slot_procedure and slot_procedure != procedure_code:
        return None
    start = appointment_start(
        {"session": {"sessionDate": session["session_date"]}, "time": slot.get("time")}
    )
    if start is None or start.date() != desired.date() or start <= now:
        return None
    # Require whole-minute times: silently dropping provider seconds would book
    # a different time from the one selected.
    if start.second or start.microsecond:
        return None
    return (
        abs((start - desired).total_seconds()),
        start,
        session["session_id"],
        session["session_date"],
        slot,
    )


def _preview_response(
    entry_id: str,
    appointment: dict[str, Any] | None,
    constraints: PlanningConstraints,
) -> dict[str, Any]:
    """Describe a search result and the limits of the information used to plan it."""
    return {
        "config_entry_id": entry_id,
        "success": appointment is not None,
        "status": "preview" if appointment else "no_match",
        "message": "Found best available appointment (not booked)."
        if appointment
        else "No available appointment matched the requested date and time window.",
        "appointment": appointment,
        "error": None if appointment else "No matching appointment",
        "warnings": list(constraints.warnings),
        "provider_earliest_date": constraints.provider_earliest_date.isoformat()
        if constraints.provider_earliest_date
        else None,
        "last_donation_date": constraints.last_donation_date.isoformat()
        if constraints.last_donation_date
        else None,
    }


def _planner_notification(response: dict[str, Any]) -> str:
    """Keep notification formatting separate from request and booking decisions."""
    message = response["message"]
    if appointment := response["appointment"]:
        message += f"\n\n{appointment['date']} at {appointment['time']}."
    if response["warnings"]:
        message += "\n\n" + "\n".join(response["warnings"])
    return message


async def setup_booking_helper_service(hass: HomeAssistant) -> None:
    """Register the planner independently of whether accounts are available."""
    if hass.services.has_service(DOMAIN, SERVICE_BOOKING_HELPER):
        return

    async def async_booking_helper_service(call: ServiceCall) -> dict[str, Any]:
        entry = await async_resolve_entry(hass, call)
        # A fresh read is required before checking provider eligibility. Never
        # continue from stale cached data when the refresh has failed.
        await async_refresh_checked(entry)
        coordinator = entry.runtime_data
        if not isinstance(coordinator.data, dict):
            raise HomeAssistantError("Blood Donor account data is unavailable")
        now = _provider_now()
        constraints = planning_constraints(
            coordinator.data, now, call.data["min_days_from_last_appointment"]
        )
        target = resolve_target_date(call.data, constraints.earliest_date)
        if call.data["auto_book"] and not constraints.automatic_booking_allowed:
            raise ServiceValidationError(
                "Automatic booking is unavailable: " + " ".join(constraints.warnings)
            )
        procedure = call.data["procedure_code"] or coordinator.api.procedure_type or ""
        sessions = await async_api_call(
            hass,
            entry,
            coordinator.api.get_sessions(
                call.data["venue_id"],
                provider_date(target),
                provider_date(target),
                procedure,
            ),
        )
        session_slots = []
        for session in candidate_sessions(sessions, target):
            slots = await async_api_call(
                hass,
                entry,
                coordinator.api.get_slots(
                    session["session_id"],
                    session["session_date"],
                    procedure,
                ),
            )
            session_slots.append((session, slots))
        appointment = select_best_slot(
            session_slots,
            target_date=target,
            target_time=call.data["target_time"],
            tolerance_hours=call.data["tolerance_hours"],
            now=_provider_now(),
            procedure_code=procedure,
            venue_id=call.data["venue_id"],
        )
        response = _preview_response(entry.entry_id, appointment, constraints)
        if appointment and call.data["auto_book"]:
            parameters = {
                key: appointment[key]
                for key in (
                    "session_id",
                    "session_date",
                    "session_time",
                    "venue_id",
                    "procedure_code",
                )
            }
            result = await async_api_call(
                hass, entry, coordinator.api.book_appointment(**parameters)
            )
            response.update(booking_response(entry.entry_id, result, appointment))
            if response["success"] and not await async_refresh_after_booking(entry):
                response["message"] += " Account data could not yet be refreshed."
        notify_result(
            hass,
            entry.entry_id,
            SERVICE_BOOKING_HELPER,
            _planner_notification(response),
            "Blood Donor Appointment Planner",
        )
        if call.data["auto_book"] and appointment:
            raise_for_unconsumed_booking_failure(call, response)
        return response

    hass.services.async_register(
        DOMAIN,
        SERVICE_BOOKING_HELPER,
        async_booking_helper_service,
        schema=SERVICE_SCHEMA_BOOKING_HELPER,
        supports_response=SupportsResponse.OPTIONAL,
    )
