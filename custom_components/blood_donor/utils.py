"""Shared normalization for the provider's account and appointment data."""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

PROVIDER_TIME_ZONE = ZoneInfo("Europe/London")
_TIME_PATTERN = re.compile(r"(?:T?\d{4}|\d{2}:\d{2}(?::\d{2})?)\Z")
_INACTIVE_STATUSES = {"cancelled", "canceled", "completed", "donated", "attended"}


def text_value(value: Any, default: str = "") -> str:
    """Return a string without coercing malformed personal data into text."""
    return value.strip() if isinstance(value, str) and value.strip() else default


def number_value(value: Any, *, integer: bool = False) -> int | float | None:
    """Return a finite, nonnegative count or credit value, or unknown."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number < 0 or (integer and not number.is_integer()):
        return None
    return int(number) if number.is_integer() else number


def provider_date(value: Any) -> date | None:
    """Parse a provider calendar date; midnight in sessionDate is not a slot time."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        return None


def appointment_start(appointment: dict[str, Any]) -> datetime | None:
    """Return the actual slot clock on its UK session date, never an invented time."""
    if not isinstance(appointment, dict):
        return None
    cached = appointment.get("_start")
    if isinstance(cached, datetime) and cached.tzinfo is not None:
        return cached
    session = appointment.get("session")
    if not isinstance(session, dict):
        return None
    session_date = provider_date(session.get("sessionDate"))
    slot_time = appointment.get("time")
    if (
        session_date is None
        or not isinstance(slot_time, str)
        or not _TIME_PATTERN.fullmatch(slot_time)
    ):
        return None
    clock_text = slot_time.removeprefix("T")
    if int(clock_text[:2]) > 23:
        return None
    try:
        clock = time.fromisoformat(clock_text)
    except ValueError:
        return None
    start = datetime.combine(session_date, clock, PROVIDER_TIME_ZONE)
    # A nonexistent or ambiguous wall clock cannot identify one appointment.
    # NHS slot clocks have no UTC offset with which to resolve the autumn fold.
    round_trip = start.astimezone(UTC).astimezone(PROVIDER_TIME_ZONE)
    if round_trip.replace(tzinfo=None) != start.replace(tzinfo=None):
        return None
    if start.utcoffset() != start.replace(fold=1).utcoffset():
        return None
    return start


def appointment_end(appointment: dict[str, Any]) -> datetime | None:
    """Return the display end using the existing estimated procedure durations."""
    if not isinstance(appointment, dict):
        return None
    cached = appointment.get("_end")
    if isinstance(cached, datetime) and cached.tzinfo is not None:
        return cached
    start = appointment_start(appointment)
    if start is None:
        return None
    code = text_value(appointment.get("procedureCode")).upper()
    procedure = text_value(appointment.get("procedureDescription")).lower()
    if code == "PLT" or "platelet" in procedure or "plt" in procedure:
        minutes = 90
    elif code == "PLS" or "plasma" in procedure or "pls" in procedure:
        minutes = 60
    else:
        minutes = 45
    return (start.astimezone(UTC) + timedelta(minutes=minutes)).astimezone(
        PROVIDER_TIME_ZONE
    )


def appointment_is_active(appointment: dict[str, Any]) -> bool:
    """Exclude explicit inactive records without guessing abbreviated statuses."""
    if not isinstance(appointment, dict):
        return False
    if any(
        appointment.get(key) is True
        for key in ("isCancelled", "isCanceled", "cancelled", "canceled", "isCompleted")
    ):
        return False
    return not any(
        text_value(appointment.get(key)).lower() in _INACTIVE_STATUSES
        for key in ("status", "statusDescription", "appointmentStatus")
    )


def appointment_is_cancelled(appointment: dict[str, Any]) -> bool:
    """Identify explicit cancellation; one-letter status meanings are not assumed."""
    if not isinstance(appointment, dict):
        return False
    return any(
        appointment.get(key) is True
        for key in ("isCancelled", "isCanceled", "cancelled", "canceled")
    ) or any(
        text_value(appointment.get(key)).lower() in {"cancelled", "canceled"}
        for key in ("status", "statusDescription", "appointmentStatus")
    )


def appointment_details(appointment: dict[str, Any]) -> dict[str, str]:
    """Share display fields between sensors and calendar without exposing raw data."""
    session = appointment.get("session")
    session = session if isinstance(session, dict) else {}
    venue = session.get("venue")
    venue = venue if isinstance(venue, dict) else {}
    address = venue.get("address")
    address = address if isinstance(address, dict) else {}
    lines = address.get("lines")
    return {
        "procedure": text_value(
            appointment.get("procedureDescription"), "Blood Donation"
        ),
        "venue": text_value(venue.get("venueName"), "Unknown"),
        "address": ", ".join(
            line.strip() for line in lines if isinstance(line, str) and line.strip()
        )
        if isinstance(lines, list)
        else "",
        "postcode": text_value(address.get("postcode")),
    }


def upcoming_appointments(
    appointments: Any, now: datetime | None = None
) -> list[dict[str, Any]]:
    """Return current and future active appointments in start-time order."""
    if not isinstance(appointments, list):
        return []
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=PROVIDER_TIME_ZONE)
    candidates = []
    for appointment in appointments:
        if not appointment_is_active(appointment):
            continue
        start = appointment_start(appointment)
        end = appointment_end(appointment)
        if start is not None and end is not None and end > now:
            candidates.append((start, appointment))
    return [
        appointment for _, appointment in sorted(candidates, key=lambda item: item[0])
    ]


def get_next_appointment(
    appointments: Any, now: datetime | None = None
) -> dict[str, Any] | None:
    """Return an ongoing or upcoming appointment without hiding valid neighbours."""
    appointments = upcoming_appointments(appointments, now)
    return appointments[0] if appointments else None


def _normalize_appointment(appointment: Any) -> dict[str, Any] | None:
    """Copy one usable record and make optional display fields safe to read."""
    if not isinstance(appointment, dict):
        return None
    result = {
        key: value
        for key, value in appointment.items()
        if key not in {"_start", "_end"}
    }
    start = appointment_start(result)
    end = appointment_end(result)
    if start is None or end is None:
        return None
    session = dict(result["session"])
    raw_venue = session.get("venue")
    venue = dict(raw_venue) if isinstance(raw_venue, dict) else {}
    raw_address = venue.get("address")
    address = dict(raw_address) if isinstance(raw_address, dict) else {}
    lines = address.get("lines")
    address["lines"] = (
        [line.strip() for line in lines if isinstance(line, str) and line.strip()]
        if isinstance(lines, list)
        else []
    )
    address["postcode"] = text_value(address.get("postcode"))
    venue["address"] = address
    venue["venueName"] = text_value(venue.get("venueName"), "Unknown")
    session["venue"] = venue
    result["session"] = session
    result["procedureDescription"] = text_value(
        result.get("procedureDescription"), "Blood Donation"
    )
    result["_start"] = start
    result["_end"] = end
    return result


def _normalize_awards(value: Any) -> dict[str, Any] | None:
    """Keep endpoint and field absence distinct from a genuine zero."""
    if not isinstance(value, dict):
        return None
    awards = dict(value)
    awards["awardState"] = text_value(value.get("awardState")) or None
    awards["totalAwards"] = number_value(value.get("totalAwards"), integer=True)
    awards["totalCredits"] = number_value(value.get("totalCredits"))
    source = value.get("awards")
    normalized = []
    complete = isinstance(source, list) and value.get("_awards_complete", True) is True
    for item in source if isinstance(source, list) else []:
        if not isinstance(item, dict):
            complete = False
            continue
        award = dict(item)
        award["title"] = text_value(item.get("title")) or None
        award["creditCriteria"] = number_value(item.get("creditCriteria"))
        award["isAchieved"] = (
            item.get("isAchieved") if isinstance(item.get("isAchieved"), bool) else None
        )
        if award["title"] is None or award["creditCriteria"] is None:
            complete = False
        normalized.append(award)
    awards["awards"] = normalized
    awards["_awards_complete"] = complete
    return awards


def normalize_account_data(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a refresh while preserving source data and healthy fields."""
    data = dict(raw)
    source = raw.get("appointments")
    appointments = []
    complete = (
        isinstance(source, list) and raw.get("appointments_available", True) is True
    )
    for item in source if isinstance(source, list) else []:
        appointment = _normalize_appointment(item)
        if appointment is None:
            complete = False
        else:
            appointments.append(appointment)
    data["appointments"] = sorted(appointments, key=lambda item: item["_start"])
    data["appointments_available"] = complete
    data["donationCredit"] = number_value(raw.get("donationCredit"))
    data["awards"] = _normalize_awards(raw.get("awards"))
    data["eligibility"] = (
        dict(raw["eligibility"]) if isinstance(raw.get("eligibility"), dict) else {}
    )
    return data
