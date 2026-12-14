"""Validate and summarize provider search results for actions and the planner."""

from typing import Any

import voluptuous as vol

from .service_helpers import (
    finite_number,
    normalize_time,
    provider_date,
    provider_time,
    safe_text,
)
from .utils import provider_identifier


def available_sessions(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize availability summaries while skipping malformed individual rows."""
    result = []
    for session in sessions:
        if not isinstance(session, dict):
            continue
        session_id = provider_identifier(session.get("sessionId"))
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
        procedure = provider_identifier(slot.get("procedureCode"))
        if slot.get("procedureCode") not in (None, "") and not procedure:
            continue
        result.append(
            {
                "time": clock,
                "session_time": provider_time(clock),
                "procedure_code": procedure,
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
        venue_id = provider_identifier(venue.get("venueId"))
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
