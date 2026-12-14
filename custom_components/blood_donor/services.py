"""Account actions for Blood Donor, using the shared API and runtime data."""

from datetime import timedelta
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .booking_helper import setup_booking_helper_service
from .const import DOMAIN
from .service_helpers import (
    action_example,
    async_api_call,
    async_refresh_after_booking,
    async_refresh_checked,
    async_resolve_entry,
    booking_response,
    display_text,
    finite_number,
    non_empty_string,
    normalize_time,
    notify_result,
    provider_date,
    provider_time,
    raise_for_unconsumed_booking_failure,
    safe_text,
)
from .utils import PROVIDER_TIME_ZONE

SERVICE_REFRESH = "refresh"
SERVICE_AVAILABLE_APPOINTMENTS = "available_appointments"
SERVICE_SESSION_SLOTS = "session_slots"
SERVICE_BOOK_APPOINTMENT = "book_appointment"
SERVICE_VENUE_SEARCH = "venue_search"

_TARGET = {vol.Optional("config_entry_id"): non_empty_string}
_PROCEDURE = {vol.Optional("procedure_code", default=""): cv.string}
SERVICE_SCHEMA_REFRESH = vol.Schema(_TARGET, extra=vol.PREVENT_EXTRA)
SERVICE_SCHEMA_AVAILABLE_APPOINTMENTS = vol.Schema(
    {
        **_TARGET,
        **_PROCEDURE,
        vol.Required("venue_id"): non_empty_string,
        vol.Optional("start_date"): cv.date,
        vol.Optional("end_date"): cv.date,
    },
    extra=vol.PREVENT_EXTRA,
)
SERVICE_SCHEMA_SESSION_SLOTS = vol.Schema(
    {
        **_TARGET,
        **_PROCEDURE,
        vol.Required("session_id"): non_empty_string,
        vol.Required("session_date"): provider_date,
        vol.Optional("venue_id"): non_empty_string,
    },
    extra=vol.PREVENT_EXTRA,
)
SERVICE_SCHEMA_BOOK_APPOINTMENT = vol.Schema(
    {
        **_TARGET,
        **_PROCEDURE,
        vol.Required("session_id"): non_empty_string,
        vol.Required("session_date"): provider_date,
        vol.Required("session_time"): provider_time,
        vol.Required("venue_id"): non_empty_string,
    },
    extra=vol.PREVENT_EXTRA,
)
SERVICE_SCHEMA_VENUE_SEARCH = vol.Schema(
    {
        **_TARGET,
        **_PROCEDURE,
        vol.Required("search_criteria"): non_empty_string,
        vol.Optional("start_date"): cv.date,
        vol.Optional("max_distance", default=20.0): lambda value: finite_number(
            value, 500
        ),
    },
    extra=vol.PREVENT_EXTRA,
)


def available_sessions(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize availability summaries while skipping malformed individual rows."""
    result = []
    for session in sessions:
        if not isinstance(session, dict):
            continue
        session_id = safe_text(session.get("sessionId"))
        try:
            session_date = provider_date(session.get("sessionDate"))
        except vol.Invalid:
            continue
        periods = session.get("periods")
        if not session_id or not isinstance(periods, list):
            continue
        available = [_period_summary(period) for period in periods]
        available = [period for period in available if period is not None]
        count = sum(period["available_slots"] for period in available)
        if count:
            result.append(
                {
                    "session_id": session_id,
                    "session_date": session_date,
                    "date": session_date[:10],
                    "total_available": count,
                    "periods": available,
                }
            )
    return sorted(result, key=lambda item: (item["date"], item["session_id"]))


def _period_summary(period: Any) -> dict[str, Any] | None:
    if not isinstance(period, dict):
        return None
    try:
        count = finite_number(period.get("availableSlots"), 100000)
        if not count or not count.is_integer():
            return None
    except vol.Invalid:
        return None
    times: dict[str, str | None] = {}
    for field, key in (("start_time", "startTime"), ("end_time", "endTime")):
        try:
            times[field] = normalize_time(period.get(key))
        except vol.Invalid:
            times[field] = None
    return {**times, "available_slots": int(count)}


def slot_summaries(slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expose only the fields needed to select an appointment."""
    result = []
    for slot in slots:
        if not isinstance(slot, dict):
            continue
        try:
            clock = normalize_time(slot.get("time"))
        except vol.Invalid:
            continue
        result.append(
            {
                "time": clock,
                "session_time": provider_time(clock),
                "procedure_code": safe_text(slot.get("procedureCode")),
                "procedure": safe_text(slot.get("procedureDescription")),
                "last_one_available": slot.get("lastOneAvailable") is True,
            }
        )
    return sorted(result, key=lambda item: (item["time"], item["procedure_code"]))


def venue_summaries(
    venues: list[dict[str, Any]], max_distance: float
) -> list[dict[str, Any]]:
    """Do not present an unknown distance as zero or copy raw account payloads."""
    result = []
    for item in venues:
        if not isinstance(item, dict) or not isinstance(
            venue := item.get("venue"), dict
        ):
            continue
        try:
            distance = finite_number(item.get("venueDistance"), max_distance)
        except vol.Invalid:
            continue
        venue_id = safe_text(venue.get("venueId"))
        if not venue_id:
            continue
        address = venue.get("address")
        address = address if isinstance(address, dict) else {}
        lines = address.get("lines")
        lines = lines if isinstance(lines, list) else []
        try:
            next_session = provider_date(item.get("dateOfNextSession"))[:10]
        except vol.Invalid:
            next_session = None
        result.append(
            {
                "venue_id": venue_id,
                "venue_name": safe_text(venue.get("venueName")),
                "distance_miles": distance,
                "address": ", ".join(
                    line for value in lines if (line := safe_text(value))
                ),
                "postcode": safe_text(address.get("postcode")),
                "next_session": next_session,
                "is_donor_centre": item.get("isDonorCentre") is True,
                "is_community_centre": item.get("isCommunityCentre") is True,
            }
        )
    return sorted(result, key=lambda item: (item["distance_miles"], item["venue_id"]))


async def async_setup_services(hass: HomeAssistant) -> None:
    """Register account actions once, including when no account can be loaded."""

    async def async_refresh(call: ServiceCall) -> dict[str, Any]:
        entry = await async_resolve_entry(hass, call)
        await async_refresh_checked(entry)
        return {"config_entry_id": entry.entry_id, "success": True}

    async def async_available_appointments(call: ServiceCall) -> dict[str, Any]:
        entry = await async_resolve_entry(hass, call)
        start = call.data.get(
            "start_date", dt_util.utcnow().astimezone(PROVIDER_TIME_ZONE).date()
        )
        end = call.data.get("end_date", start + timedelta(days=90))
        if end < start or (end - start).days > 366:
            raise ServiceValidationError(
                "The search end must be within 366 days after the start"
            )
        venue_id = call.data["venue_id"]
        procedure = call.data["procedure_code"]
        sessions = available_sessions(
            await async_api_call(
                hass,
                entry,
                entry.runtime_data.api.get_sessions(
                    venue_id, provider_date(start), provider_date(end), procedure
                ),
            )
        )
        cache = entry.runtime_data.session_cache
        for session in sessions:
            cache[session["session_id"]] = {
                "session_date": session["session_date"],
                "venue_id": venue_id,
                "procedure_code": procedure,
            }
        while len(cache) > 500:
            cache.pop(next(iter(cache)))
        lines = [
            f"- {session['date']}: {session['total_available']} slots (session {display_text(session['session_id'])})"
            for session in sessions[:25]
        ]
        message = (
            "\n".join(lines)
            or "No available appointments were found in the requested date range."
        )
        if sessions:
            first = sessions[0]
            message += "\n\n" + action_example(
                SERVICE_SESSION_SLOTS,
                {
                    "config_entry_id": entry.entry_id,
                    "session_id": first["session_id"],
                    "session_date": first["session_date"],
                    "venue_id": venue_id,
                    "procedure_code": procedure,
                },
            )
        if len(sessions) > 25:
            message += "\n\nThe notification shows the first 25 sessions; the action response contains all results."
        notify_result(
            hass,
            entry.entry_id,
            SERVICE_AVAILABLE_APPOINTMENTS,
            message,
            "Blood Donor Available Appointments",
        )
        return {
            "config_entry_id": entry.entry_id,
            "venue_id": venue_id,
            "sessions": sessions,
        }

    async def async_session_slots(call: ServiceCall) -> dict[str, Any]:
        entry = await async_resolve_entry(hass, call)
        session_id = call.data["session_id"]
        session_date = call.data["session_date"]
        cached = entry.runtime_data.session_cache.get(session_id, {})
        if cached.get("session_date") != session_date:
            cached = {}
        venue_id = call.data.get("venue_id") or cached.get("venue_id")
        slots = slot_summaries(
            await async_api_call(
                hass,
                entry,
                entry.runtime_data.api.get_slots(
                    session_id, session_date, call.data["procedure_code"]
                ),
            )
        )
        message = (
            "\n".join(
                f"- {slot['time']} — {display_text(slot['procedure'])}"
                for slot in slots[:30]
            )
            or "No available appointment slots were found."
        )
        if slots and venue_id:
            first = slots[0]
            message += "\n\n" + action_example(
                SERVICE_BOOK_APPOINTMENT,
                {
                    "config_entry_id": entry.entry_id,
                    "session_id": session_id,
                    "session_date": session_date,
                    "session_time": first["session_time"],
                    "venue_id": venue_id,
                    "procedure_code": first["procedure_code"]
                    or call.data["procedure_code"],
                },
            )
        elif slots:
            message += (
                "\n\nSupply venue_id to generate a booking action for this session."
            )
        if len(slots) > 30:
            message += "\n\nThe notification shows the first 30 slots; the action response contains all results."
        notify_result(
            hass,
            entry.entry_id,
            SERVICE_SESSION_SLOTS,
            message,
            "Blood Donor Appointment Slots",
        )
        return {
            "config_entry_id": entry.entry_id,
            "session_id": session_id,
            "session_date": session_date,
            "venue_id": venue_id,
            "slots": slots,
        }

    async def async_book_appointment(call: ServiceCall) -> dict[str, Any]:
        entry = await async_resolve_entry(hass, call)
        parameters = {
            key: call.data[key]
            for key in (
                "session_id",
                "session_date",
                "session_time",
                "venue_id",
                "procedure_code",
            )
        }
        result = await async_api_call(
            hass, entry, entry.runtime_data.api.book_appointment(**parameters)
        )
        appointment = {
            **parameters,
            "date": parameters["session_date"][:10],
            "time": normalize_time(parameters["session_time"]),
        }
        response = booking_response(entry.entry_id, result, appointment)
        if response["success"] and not await async_refresh_after_booking(entry):
            response["message"] += " Account data could not yet be refreshed."
        notify_result(
            hass,
            entry.entry_id,
            SERVICE_BOOK_APPOINTMENT,
            response["message"],
            "Blood Donor Booking",
        )
        raise_for_unconsumed_booking_failure(call, response)
        return response

    async def async_venue_search(call: ServiceCall) -> dict[str, Any]:
        entry = await async_resolve_entry(hass, call)
        venues = venue_summaries(
            await async_api_call(
                hass,
                entry,
                entry.runtime_data.api.get_venues(
                    call.data["search_criteria"],
                    provider_date(
                        call.data.get(
                            "start_date",
                            dt_util.utcnow().astimezone(PROVIDER_TIME_ZONE).date(),
                        )
                    ),
                    call.data["procedure_code"],
                ),
            ),
            call.data["max_distance"],
        )
        message = (
            "\n".join(
                f"- {display_text(venue['venue_name'])} ({display_text(venue['venue_id'])}): {venue['distance_miles']:.1f} miles"
                for venue in venues[:25]
            )
            or "No venues with a known distance were found within the requested range."
        )
        if venues:
            message += "\n\n" + action_example(
                SERVICE_AVAILABLE_APPOINTMENTS,
                {
                    "config_entry_id": entry.entry_id,
                    "venue_id": venues[0]["venue_id"],
                    "procedure_code": call.data["procedure_code"],
                },
            )
        if len(venues) > 25:
            message += "\n\nThe notification shows the first 25 venues; the action response contains all results."
        notify_result(
            hass,
            entry.entry_id,
            SERVICE_VENUE_SEARCH,
            message,
            "Blood Donor Venue Search",
        )
        return {"config_entry_id": entry.entry_id, "venues": venues}

    actions = (
        (SERVICE_REFRESH, async_refresh, SERVICE_SCHEMA_REFRESH),
        (
            SERVICE_AVAILABLE_APPOINTMENTS,
            async_available_appointments,
            SERVICE_SCHEMA_AVAILABLE_APPOINTMENTS,
        ),
        (SERVICE_SESSION_SLOTS, async_session_slots, SERVICE_SCHEMA_SESSION_SLOTS),
        (
            SERVICE_BOOK_APPOINTMENT,
            async_book_appointment,
            SERVICE_SCHEMA_BOOK_APPOINTMENT,
        ),
        (SERVICE_VENUE_SEARCH, async_venue_search, SERVICE_SCHEMA_VENUE_SEARCH),
    )
    for action, handler, schema in actions:
        if not hass.services.has_service(DOMAIN, action):
            hass.services.async_register(
                DOMAIN,
                action,
                handler,
                schema=schema,
                supports_response=SupportsResponse.OPTIONAL,
            )
    await setup_booking_helper_service(hass)
