"""Validation, account targeting and safe results shared by account actions."""

from __future__ import annotations

import html
import json
import logging
import math
import re
from collections.abc import Awaitable, Mapping
from datetime import date, datetime, time
from typing import TYPE_CHECKING, Any, TypeVar

import voluptuous as vol
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers import config_validation as cv

from .api import (
    AuthenticationError,
    BloodDonorError,
    BookingEligibilityError,
    BookingStorageError,
    CannotConnect,
    InvalidResponse,
    RateLimited,
)
from .const import DOMAIN

if TYPE_CHECKING:
    from .api import BookingResult
    from .coordinator import BloodDonorConfigEntry

_LOGGER = logging.getLogger(__name__)
_T = TypeVar("_T")


def non_empty_string(value: Any) -> str:
    """Reject blank identifiers without echoing their contents in errors."""
    result = cv.string(value).strip()
    if not result or len(result) > 255 or any(ord(char) < 32 for char in result):
        raise vol.Invalid("expected a nonempty string of at most 255 characters")
    return result


def finite_number(value: Any, maximum: float) -> float:
    """Validate a nonnegative finite number, without silently accepting booleans."""
    if isinstance(value, bool):
        raise vol.Invalid("expected a finite nonnegative number")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise vol.Invalid("expected a finite nonnegative number") from None
    if not math.isfinite(result) or not 0 <= result <= maximum:
        raise vol.Invalid(f"number must be between 0 and {maximum:g}")
    return result


def normalize_time(value: Any) -> str:
    """Accept clock or provider minute times, including the UI's zero seconds."""
    if isinstance(value, time):
        if value.tzinfo is not None or value.second or value.microsecond:
            raise vol.Invalid("time must have whole-minute precision and no time zone")
        return value.strftime("%H:%M")
    if not isinstance(value, str):
        raise vol.Invalid("expected HH:MM or THHMM")
    match = re.fullmatch(r"(?:T?(\d{2})(\d{2})|(\d{2}):(\d{2})(?::00)?)", value)
    if match is None:
        raise vol.Invalid("expected HH:MM or THHMM")
    try:
        clock = time(int(match[1] or match[3]), int(match[2] or match[4]))
    except ValueError:
        raise vol.Invalid("time must be a valid clock time") from None
    return clock.strftime("%H:%M")


def provider_time(value: Any) -> str:
    """Return the provider's canonical minute-time representation."""
    return "T" + normalize_time(value).replace(":", "")


def provider_date(value: Any) -> str:
    """Validate a session date, retaining compatibility with ISO midnight inputs."""
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        return value.isoformat() + "T00:00:00"
    elif isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value).isoformat() + "T00:00:00"
        except ValueError:
            raise vol.Invalid("expected a valid session date") from None
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            raise vol.Invalid("expected an ISO session date at midnight") from None
    else:
        raise vol.Invalid("expected an ISO session date at midnight")
    if parsed.time() != time.min:
        raise vol.Invalid("session_date must be a date or an ISO date at midnight")
    return parsed.date().isoformat() + "T00:00:00"


def safe_text(value: Any, limit: int = 200) -> str:
    """Copy only bounded display text from the provider's intended public fields."""
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def display_text(value: str) -> str:
    """Quote external display text when composing a Markdown notification."""
    return re.sub(r"([\\`*_{}\[\]()#+!|])", r"\\\1", html.escape(value))


def action_example(action: str, data: Mapping[str, Any]) -> str:
    """Build a YAML example with quoted values and an explicit account target."""
    lines = ["```yaml", f"action: {DOMAIN}.{action}", "data:"]
    lines.extend(f"  {key}: {json.dumps(value)}" for key, value in data.items())
    return "\n".join([*lines, "```"])


async def async_resolve_entry(
    hass: HomeAssistant, call: ServiceCall
) -> BloodDonorConfigEntry:
    """Authorize account-wide access and require one explicitly resolved account."""
    if call.context.user_id:
        user = await hass.auth.async_get_user(call.context.user_id)
        if user is None or not user.is_admin:
            raise Unauthorized(context=call.context)

    requested = call.data.get("config_entry_id")
    if requested is not None:
        entry = hass.config_entries.async_get_entry(requested)
        if entry is None or entry.domain != DOMAIN:
            raise ServiceValidationError(
                "The selected Blood Donor account does not exist"
            )
        if (
            entry.state is not ConfigEntryState.LOADED
            or getattr(entry, "runtime_data", None) is None
        ):
            raise ServiceValidationError(
                "The selected Blood Donor account is not loaded"
            )
        return entry

    entries = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if entry.state is ConfigEntryState.LOADED
        and getattr(entry, "runtime_data", None) is not None
    ]
    if not entries:
        raise ServiceValidationError("No Blood Donor account is loaded")
    if len(entries) != 1:
        raise ServiceValidationError(
            "Select config_entry_id when more than one Blood Donor account is loaded"
        )
    return entries[0]


def api_error_message(error: Exception) -> str:
    """Map error types to fixed text, never to the upstream body or exception text."""
    if isinstance(error, AuthenticationError):
        return "Blood Donor authentication failed. Reauthenticate the selected account in Settings."
    if isinstance(error, BookingEligibilityError):
        return error.message
    if isinstance(error, BookingStorageError):
        return "Blood Donor booking safety record unavailable. No new booking request was sent."
    if isinstance(error, RateLimited):
        return "The Blood Donor service is rate limiting requests. Wait before making another request."
    if isinstance(error, CannotConnect):
        return "The Blood Donor service could not be reached."
    if isinstance(error, InvalidResponse):
        return "The Blood Donor service returned an invalid response."
    return "The Blood Donor request could not be completed."


async def async_api_call(
    hass: HomeAssistant, entry: BloodDonorConfigEntry, request: Awaitable[_T]
) -> _T:
    """Translate the client boundary into safe, visible Home Assistant failures."""
    try:
        return await request
    except AuthenticationError as error:
        entry.async_start_reauth(hass)
        raise HomeAssistantError(api_error_message(error)) from None
    except BloodDonorError as error:
        raise HomeAssistantError(api_error_message(error)) from None
    except Exception:
        # Do not log exception text or traceback: either can carry response data.
        _LOGGER.error("Unexpected failure while processing a Blood Donor request")
        raise HomeAssistantError(
            "The Blood Donor request could not be completed"
        ) from None


async def async_refresh_checked(entry: BloodDonorConfigEntry) -> None:
    """Ensure a failed refresh cannot leave an action using a stale snapshot."""
    try:
        await entry.runtime_data.async_refresh()
    except Exception:
        raise HomeAssistantError("Blood Donor account refresh failed") from None
    if not entry.runtime_data.last_update_success:
        raise HomeAssistantError(
            "Blood Donor account data is unavailable after refresh"
        )


async def async_refresh_after_booking(entry: BloodDonorConfigEntry) -> bool:
    """Refresh entities without turning a confirmed booking into a false failure."""
    try:
        await async_refresh_checked(entry)
    except HomeAssistantError:
        return False
    return True


def notify_result(
    hass: HomeAssistant, entry_id: str, action: str, message: str, title: str
) -> None:
    """Use an account-scoped notification with no personal identifiers in its ID."""
    persistent_notification.async_create(
        hass,
        message,
        title=title,
        notification_id=f"{DOMAIN}_{entry_id}_{action}",
    )


def booking_response(
    entry_id: str, result: BookingResult, appointment: dict[str, Any]
) -> dict[str, Any]:
    """Expose the three booking outcomes without copying a raw provider body."""
    messages = {
        "confirmed": "Appointment booked successfully",
        "rejected": "The booking was not accepted. Check the selected slot and your account on blood.co.uk.",
        "unknown": "The booking outcome is unknown. Check your account on blood.co.uk before any further booking attempt.",
    }
    status = result.status if result.status in messages else "unknown"
    message = messages[status]
    return {
        "config_entry_id": entry_id,
        "success": status == "confirmed",
        "status": status,
        "message": message,
        "appointment": appointment,
        "error": None if status == "confirmed" else message,
    }


def raise_for_unconsumed_booking_failure(
    call: ServiceCall, response: Mapping[str, Any]
) -> None:
    """Keep failures visible in automation traces even without a response variable."""
    if not response["success"] and not call.return_response:
        raise HomeAssistantError(response["message"])
