"""Find an appointment using explicit consent and verified planning constraints."""

from datetime import date, datetime, time, timedelta
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .availability import available_sessions, slot_summaries
from .compat import vol
from .const import DOMAIN
from .coordinator import BloodDonorDataUpdateCoordinator
from .planning import (
    PlanningConstraints,
    has_booking_capacity,
    last_completed_donation,
    planning_constraints,
)
from .service_helpers import (
    async_api_call,
    async_refresh_checked,
    async_resolve_entry,
    async_submit_booking,
    finite_number,
    non_empty_string,
    normalize_time,
    notify_result,
    procedure_code,
    provider_date,
    raise_for_unconsumed_booking_failure,
)
from .utils import (
    PROVIDER_TIME_ZONE,
    appointment_start,
)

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


def validate_limit(value: Any) -> int:
    """Reject fractional counts and invalid limits."""
    count = finite_number(value, 20)
    if count < 1 or not count.is_integer():
        raise vol.Invalid("expected a whole number from 1 to 20")
    return int(count)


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
            vol.Optional("procedure_code", default=""): procedure_code,
            vol.Optional("max_upcoming"): validate_limit,
            vol.Optional("auto_book", default=False): validate_auto_book,
            vol.Optional(
                "min_days_from_last_appointment", default=14
            ): validate_spacing,
        },
        extra=vol.PREVENT_EXTRA,
    ),
    _one_date_mode,
)


async def get_last_donation_date(
    hass: HomeAssistant, coordinator: BloodDonorDataUpdateCoordinator
) -> date | None:
    """Compatibility helper: never fabricate history after a missing or failed read."""
    if not coordinator.data or not coordinator.last_update_success:
        try:
            await coordinator.async_refresh()
        except Exception:
            return None
    if not coordinator.last_update_success or not isinstance(coordinator.data, dict):
        return None
    return last_completed_donation(coordinator.data, _provider_now())


def resolve_target_date(data: dict[str, Any], earliest: date) -> date:
    """Use an explicit date exactly, or compute the next preferred weekday."""
    if "target_date" in data:
        target: date = data["target_date"]
        if target < earliest:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="before_eligibility"
            )
        return target
    day = DAYS_OF_WEEK[data["target_day_of_week"]]
    try:
        return earliest + timedelta(days=(day - earliest.weekday()) % 7)
    except OverflowError:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="weekday_out_of_range"
        ) from None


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
        for slot in slot_summaries(slots):
            if procedure_code and slot["procedure_code"] not in ("", procedure_code):
                continue
            start = appointment_start(
                {
                    "session": {"sessionDate": session["session_date"]},
                    "time": slot["time"],
                }
            )
            if start is None or start.date() != target_date or start <= now:
                continue
            difference = abs((start - desired).total_seconds())
            if difference <= tolerance_hours * 3600:
                candidates.append(
                    (
                        difference,
                        start,
                        session["session_id"],
                        session["session_date"],
                        slot,
                    )
                )
    if not candidates:
        return None
    difference, start, session_id, session_date, slot = min(
        candidates, key=lambda item: item[:3]
    )
    return {
        "date": target_date.isoformat(),
        "start": start.isoformat(),
        "day_of_week": target_date.strftime("%A"),
        "time": start.strftime("%H:%M"),
        "venue_id": venue_id,
        "procedure": slot["procedure"],
        "procedure_code": slot["procedure_code"] or procedure_code,
        "session_id": session_id,
        "session_date": session_date,
        "session_time": slot["session_time"],
        "time_difference": f"{difference / 3600:.1f}",
    }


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
        "spacing_from_date": constraints.spacing_from_date.isoformat()
        if constraints.spacing_from_date
        else None,
        "last_donation_date": constraints.last_donation_date.isoformat()
        if constraints.last_donation_date
        else None,
    }


def _planner_notification(response: dict[str, Any]) -> str:
    """Keep notification formatting separate from request and booking decisions."""
    message: str = response["message"]
    if appointment := response["appointment"]:
        message += f"\n\n{appointment['date']} at {appointment['time']}."
    if response["warnings"]:
        message += "\n\n" + "\n".join(response["warnings"])
    return message


async def async_booking_helper(call: ServiceCall) -> dict[str, Any]:
    """Find a candidate and only book it with explicit consent."""
    hass = call.hass
    entry = await async_resolve_entry(call)
    # A fresh read is required before checking provider eligibility. Never
    # continue from stale cached data when the refresh has failed.
    await async_refresh_checked(entry)
    coordinator = entry.runtime_data
    if not isinstance(coordinator.data, dict):
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="missing_account_data"
        )
    now = _provider_now()
    limit = call.data.get("max_upcoming")
    if limit is not None and not has_booking_capacity(coordinator.data, now, limit):
        return {
            "config_entry_id": entry.entry_id,
            "success": False,
            "status": "limit_reached",
            "appointment": None,
            "message": "Appointment limit reached or count unavailable. No booking attempted.",
            "error": None,
            "warnings": [],
        }
    constraints = planning_constraints(
        coordinator.data, now, call.data["min_days_from_last_appointment"]
    )
    target = resolve_target_date(call.data, constraints.earliest_date)
    if call.data["auto_book"] and not constraints.automatic_booking_allowed:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="missing_eligibility"
            if constraints.provider_earliest_date is None
            else "missing_history",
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
    for session in available_sessions(sessions):
        if session["date"] != target.isoformat():
            continue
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
        response.update(
            await async_submit_booking(
                hass,
                entry,
                appointment,
                spacing=call.data["min_days_from_last_appointment"],
                max_upcoming=limit,
            )
        )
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
