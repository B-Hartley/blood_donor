"""Account actions for Blood Donor, using the shared API and runtime data."""

from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from .availability import available_sessions, slot_summaries, venue_summaries
from .booking_helper import (
    SERVICE_BOOKING_HELPER,
    SERVICE_SCHEMA_BOOKING_HELPER,
    async_booking_helper,
)
from .compat import vol
from .const import DOMAIN
from .service_helpers import (
    action_example,
    async_api_call,
    async_refresh_checked,
    async_resolve_entry,
    async_submit_booking,
    display_text,
    finite_number,
    non_empty_string,
    normalize_time,
    notify_result,
    procedure_code,
    provider_date,
    provider_time,
    raise_for_unconsumed_booking_failure,
)
from .utils import PROVIDER_TIME_ZONE

SERVICE_REFRESH = "refresh"
SERVICE_AVAILABLE_APPOINTMENTS = "available_appointments"
SERVICE_SESSION_SLOTS = "session_slots"
SERVICE_BOOK_APPOINTMENT = "book_appointment"
SERVICE_VENUE_SEARCH = "venue_search"

_TARGET: dict[vol.Marker, object] = {vol.Optional("config_entry_id"): non_empty_string}
_PROCEDURE: dict[vol.Marker, object] = {
    vol.Optional("procedure_code", default=""): procedure_code
}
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


async def async_refresh(call: ServiceCall) -> dict[str, Any]:
    """Refresh the selected account and surface any failure."""
    entry = await async_resolve_entry(call)
    await async_refresh_checked(entry)
    return {"config_entry_id": entry.entry_id, "success": True}


async def async_available_appointments(call: ServiceCall) -> dict[str, Any]:
    """List available sessions and remember the venue for each slot search."""
    hass = call.hass
    entry = await async_resolve_entry(call)
    start = call.data.get(
        "start_date", dt_util.utcnow().astimezone(PROVIDER_TIME_ZONE).date()
    )
    try:
        end = call.data.get("end_date") or start + timedelta(days=90)
    except OverflowError:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="date_out_of_range"
        ) from None
    if end < start or (end - start).days > 366:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key="invalid_date_range"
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
    """List individual slots for one session."""
    hass = call.hass
    entry = await async_resolve_entry(call)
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
        message += "\n\nSupply venue_id to generate a booking action for this session."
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
    """Submit the explicitly chosen slot through the shared booking path."""
    hass = call.hass
    entry = await async_resolve_entry(call)
    appointment = {
        **call.data,
        "date": call.data["session_date"][:10],
        "time": normalize_time(call.data["session_time"]),
    }
    appointment.pop("config_entry_id", None)
    response = await async_submit_booking(hass, entry, appointment)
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
    """Return nearby venues with a known distance."""
    hass = call.hass
    entry = await async_resolve_entry(call)
    start = (
        call.data.get("start_date")
        or dt_util.utcnow().astimezone(PROVIDER_TIME_ZONE).date()
    )
    results = await async_api_call(
        hass,
        entry,
        entry.runtime_data.api.get_venues(
            call.data["search_criteria"],
            provider_date(start),
            call.data["procedure_code"],
        ),
    )
    venues = venue_summaries(results, call.data["max_distance"])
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


async def async_setup_services(hass: HomeAssistant) -> None:
    """Register account actions once, including when no account can be loaded."""
    actions = (
        (SERVICE_BOOKING_HELPER, async_booking_helper, SERVICE_SCHEMA_BOOKING_HELPER),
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
