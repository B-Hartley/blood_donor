"""Small asynchronous client for the Blood Donor website API.

The shared Home Assistant session remains owned by Home Assistant.  Exceptions
and diagnostic messages deliberately contain no request values or response body.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic
from typing import Any, Literal
from urllib.parse import quote

import aiohttp

from .booking_journal import BookingJournal, JournalUnavailable
from .planning import has_booking_capacity, planning_constraints
from .utils import (
    appointment_is_active,
    appointment_is_cancelled,
    appointment_start,
    normalize_account_data,
    provider_identifier,
)
from .utils import provider_date as account_date

_LOGGER = logging.getLogger(__name__)
_BASE_URL = "https://my.blood.co.uk/api"
_ACCOUNT_PATH = "/account/v2/details"
_LOGIN_TIMEOUT = 10
_REQUEST_TIMEOUT = 30
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_MAX_BOOKING_ATTEMPTS = 64


class BloodDonorError(Exception):
    """Base error containing only a fixed, safe message."""

    translation_key = "request_failed"
    message = "The Blood Donor request could not be completed."

    def __init__(self) -> None:
        super().__init__(self.message)


class AuthenticationError(BloodDonorError):
    """The account could not be authenticated."""

    translation_key = "invalid_auth"
    message = "Blood Donor authentication failed. Sign in again."


class CannotConnect(BloodDonorError):
    """The service is unreachable or temporarily unavailable."""

    translation_key = "cannot_connect"
    message = "The Blood Donor service could not be reached. Try again later."


class InvalidResponse(BloodDonorError):
    """The service returned an unusable response."""

    translation_key = "invalid_response"
    message = "The Blood Donor service returned an invalid response."


class BookingEligibilityError(BloodDonorError):
    """The final account read does not authorize the selected automatic booking."""

    translation_key = "booking_eligibility"
    message = (
        "Automatic booking stopped because current eligibility or donation "
        "history does not support the selected date. No booking request was sent."
    )


class BookingStorageError(BloodDonorError):
    """The local write-ahead booking guard cannot be trusted."""

    translation_key = "booking_storage"
    message = "Booking safety record unavailable. No new booking request was sent."


class RateLimited(BloodDonorError):
    """The service rejected requests because of its rate limit."""

    translation_key = "rate_limited"
    message = "The Blood Donor service is rate limiting requests. Try again later."


@dataclass(frozen=True, slots=True)
class BookingResult:
    """Outcome of a booking; unknown must never be presented as a rejection."""

    status: Literal["confirmed", "rejected", "unknown"]
    message: str
    appointment: dict[str, Any] | None = None


@dataclass(slots=True)
class _BookingAttempt:
    result: BookingResult
    completed_at: float


_UNKNOWN_BOOKING = BookingResult(
    "unknown",
    "The booking outcome is unknown. Check your appointments on the Blood "
    "Donor website before trying to book again. No automatic retry was sent.",
)
_REJECTED_BOOKING = BookingResult(
    "rejected",
    "The Blood Donor service rejected the booking. Check availability and "
    "your account on the Blood Donor website.",
)
_EXPIRED_BOOKING = BookingResult(
    "rejected",
    "The selected appointment time has passed or is invalid. No booking request was sent.",
)


def _utcnow() -> datetime:
    """Read the clock immediately before a booking mutation."""
    return datetime.now(UTC)


def _donor_identity(value: Any) -> str:
    """Keep string/integer provider IDs stable without accepting null or bool."""
    identity = _provider_id(value).strip()
    if not provider_identifier(identity):
        raise InvalidResponse()
    return identity


def _identifier(value: str) -> str:
    """Validate an identifier before placing it in a path or booking payload."""
    if not provider_identifier(value):
        raise InvalidResponse()
    return value


def _booking_date(value: object) -> str:
    """Canonicalize the provider's session date for duplicate checks."""
    day = account_date(value)
    if day is None:
        raise InvalidResponse()
    return day.isoformat() + "T00:00:00"


def _booking_time(value: object) -> str:
    """Canonicalize minute-resolution provider slot times."""
    if not isinstance(value, str):
        raise InvalidResponse()
    match = re.fullmatch(r"T?([0-9]{2}):?([0-9]{2})(?::00)?", value)
    if not match or int(match[1]) > 23 or int(match[2]) > 59:
        raise InvalidResponse()
    return f"T{match[1]}{match[2]}"


def _response_list(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """Reject missing result sets instead of treating a failed search as empty."""
    values = data.get(key)
    if not isinstance(values, list) or not all(isinstance(row, dict) for row in values):
        raise InvalidResponse()
    return values


def _matches_slot(appointment: dict[str, Any], payload: dict[str, str]) -> bool:
    """Find potential duplicates by venue and time before checking metadata."""
    session = appointment.get("session")
    if not isinstance(session, dict) or not isinstance(session.get("venue"), dict):
        return False
    try:
        if _booking_date(session.get("sessionDate")) != payload["sessionDate"]:
            return False
        if _booking_time(appointment.get("time")) != payload["sessionTime"]:
            return False
    except InvalidResponse:
        return False
    return str(session["venue"].get("venueId", "")) == payload["venueId"]


def _provider_id(value: Any) -> str:
    """Match only provider identifiers, never a serialized container or boolean."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise InvalidResponse()
    return str(value)


def _booking_metadata_conflicts(
    appointment: dict[str, Any], payload: dict[str, str], donor_id: str
) -> bool:
    """Do not confirm a reply that explicitly identifies a different booking.

    A verified B response may omit optional appointment metadata. When supplied,
    that metadata must agree with the request before it can establish success.
    """
    session = appointment.get("session")
    session = {} if session is None else session
    if not isinstance(session, dict):
        return True
    venue = session.get("venue")
    venue = {} if venue is None else venue
    if not isinstance(venue, dict):
        return True
    fields = [
        (appointment, "donorID", donor_id, _donor_identity),
        (appointment, "time", payload["sessionTime"], _booking_time),
        (session, "sessionDate", payload["sessionDate"], _booking_date),
        (session, "sessionId", payload["sessionID"], _provider_id),
        (session, "sessionID", payload["sessionID"], _provider_id),
        (venue, "venueId", payload["venueId"], _provider_id),
    ]
    if payload["procedureCode"]:
        fields.append(
            (appointment, "procedureCode", payload["procedureCode"], _provider_id)
        )
    for source, key, expected, normalize in fields:
        value = source.get(key)
        if value is None:
            continue
        try:
            if normalize(value) != expected:
                return True
        except InvalidResponse:
            return True
    return False


def _confirmed_booking(appointment: dict[str, Any]) -> BookingResult:
    """Retain only the matching fields in the per-account retry cache."""
    fields = {
        key: appointment[key]
        for key in ("status", "time", "procedureCode")
        if isinstance(appointment.get(key), str)
    }
    if session := appointment.get("session"):
        details = {
            key: session[key]
            for key in ("sessionId", "sessionID", "sessionDate")
            if key in session
        }
        if venue := session.get("venue"):
            details["venue"] = {"venueId": venue.get("venueId")}
        fields["session"] = details
    return BookingResult("confirmed", "The appointment is booked.", fields)


async def _read_json(response: aiohttp.ClientResponse) -> dict[str, Any]:
    """Bound the decoded body even for chunked or compressed responses."""
    content_type = response.content_type
    if content_type != "application/json" and not (
        content_type.startswith("application/") and content_type.endswith("+json")
    ):
        raise InvalidResponse()
    body = bytearray()
    async for chunk in response.content.iter_chunked(64 * 1024):
        if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
            raise InvalidResponse()
        body.extend(chunk)
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise InvalidResponse() from None
    if not isinstance(data, dict):
        raise InvalidResponse()
    return data


class BloodDonorApi:
    """Authenticated requests and serialized booking for one donor account."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str,
        password: str,
        *,
        journal: BookingJournal | None = None,
    ) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._access_token: str | None = None
        self._donor_id = ""
        self._procedure_type = ""
        self._auth_lock = asyncio.Lock()
        self._booking_lock = asyncio.Lock()
        self._journal = journal
        self._booking_stopped = False
        self._booking_attempts: dict[tuple[str, ...], _BookingAttempt] = {}

    @property
    def donor_id(self) -> str:
        """Stable identity validated by login and every account response."""
        return self._donor_id

    @property
    def procedure_type(self) -> str:
        """The account's current default donation procedure, when supplied."""
        return self._procedure_type

    async def _request(
        self,
        method: str,
        path: str,
        *,
        operation: str,
        timeout: int = _REQUEST_TIMEOUT,
        token: str | None = None,
        params: dict[str, str] | None = None,
        payload: dict[str, Any] | None = None,
    ) -> tuple[int, dict[str, Any] | None]:
        """Perform one bounded request, releasing its response on every exit."""
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        try:
            async with asyncio.timeout(timeout):
                response = await self._session.request(
                    method,
                    _BASE_URL + path,
                    headers=headers,
                    params=params,
                    json=payload,
                    allow_redirects=False,
                )
                try:
                    _LOGGER.debug(
                        "Blood Donor %s returned HTTP %s", operation, response.status
                    )
                    if response.status != 200:
                        return response.status, None
                    return response.status, await _read_json(response)
                finally:
                    response.release()
        except (TimeoutError, aiohttp.ClientError):
            raise CannotConnect() from None

    @staticmethod
    def _check_status(status: int) -> None:
        """Map HTTP failures without including the untrusted response body."""
        if status == 200:
            return
        if status in {401, 403}:
            raise AuthenticationError()
        if status == 429:
            raise RateLimited()
        if status >= 500:
            raise CannotConnect()
        raise InvalidResponse()

    async def _login_unlocked(self) -> None:
        self._access_token = None
        status, data = await self._request(
            "POST",
            "/auth/v2/login",
            operation="login",
            timeout=_LOGIN_TIMEOUT,
            payload={
                "username": self._username,
                "password": self._password,
                "platform": "web",
                "plasmaLoginAllowed": True,
            },
        )
        self._check_status(status)
        if data is None:
            raise InvalidResponse()
        token = data.get("accessToken")
        account = data.get("accountDetails")
        if (
            not isinstance(token, str)
            or not token
            or not re.fullmatch(r"[\x21-\x7e]+", token)
            or not isinstance(account, dict)
        ):
            raise InvalidResponse()
        donor_id = _donor_identity(account.get("donorID"))
        if self._donor_id and donor_id != self._donor_id:
            raise AuthenticationError()
        self._access_token = token
        self._donor_id = donor_id
        procedure = account.get("procedureType")
        if procedure is not None:
            self._procedure_type = provider_identifier(procedure)

    async def login(self) -> bool:
        """Validate credentials and identity; distinguish transport from auth errors."""
        async with self._auth_lock:
            await self._login_unlocked()
        return True

    async def _ensure_login(self) -> None:
        if self._access_token:
            return
        async with self._auth_lock:
            if not self._access_token:
                await self._login_unlocked()

    async def _refresh_login(self, failed_token: str | None) -> None:
        async with self._auth_lock:
            if self._access_token == failed_token or not self._access_token:
                await self._login_unlocked()

    async def _get(
        self,
        path: str,
        *,
        operation: str,
        params: dict[str, str] | None = None,
        timeout: int = _REQUEST_TIMEOUT,
    ) -> dict[str, Any]:
        """Retry a read once after authentication expiry, never recursively."""
        await self._ensure_login()
        for attempt in range(2):
            token = self._access_token
            status, data = await self._request(
                "GET",
                path,
                operation=operation,
                params=params,
                token=token,
                timeout=timeout,
            )
            if status == 401 and attempt == 0:
                await self._refresh_login(token)
                continue
            if status in {401, 403} and self._access_token == token:
                self._access_token = None
            self._check_status(status)
            if data is None:
                raise InvalidResponse()
            return data
        raise AuthenticationError()  # Defensive: the second 401 raises above.

    async def get_account_details(self) -> dict[str, Any]:
        """Read account details and reject any unexpected donor identity."""
        data = await self._get(
            _ACCOUNT_PATH, operation="account", timeout=_LOGIN_TIMEOUT
        )
        if _donor_identity(data.get("donorID")) != self._donor_id:
            raise AuthenticationError()
        account = dict(data)
        account["donorID"] = self._donor_id
        procedure = account.get("procedureType")
        if procedure is not None:
            self._procedure_type = provider_identifier(procedure)
        return account

    async def get_data(self) -> dict[str, Any]:
        """Keep healthy account data available when the optional awards read fails."""
        account = await self.get_account_details()
        try:
            awards = await self._get(
                "/account/awards", operation="awards", timeout=_LOGIN_TIMEOUT
            )
        except AuthenticationError:
            raise
        except BloodDonorError:
            awards = None
        account["awards"] = awards
        return account

    async def get_sessions(
        self, venue_id: str, start_date: str, end_date: str, procedure_code: str = ""
    ) -> list[dict[str, Any]]:
        """Read available sessions at a venue."""
        params = {"startDate": start_date, "endDate": end_date}
        if procedure_code:
            params["procedureCode"] = procedure_code
        data = await self._get(
            f"/sessions/{quote(_identifier(venue_id), safe='')}",
            operation="sessions",
            params=params,
        )
        return _response_list(data, "sessions")

    async def get_slots(
        self, session_id: str, session_date: str, procedure_code: str = ""
    ) -> list[dict[str, Any]]:
        """Read available appointment slots for a session."""
        params = {"sessionDate": session_date}
        if procedure_code:
            params["procedureCode"] = procedure_code
        data = await self._get(
            f"/appointments/{quote(_identifier(session_id), safe='')}/slots",
            operation="slots",
            params=params,
        )
        return _response_list(data, "slots")

    async def get_venues(
        self, search_criteria: str, start_date: str, procedure_code: str = ""
    ) -> list[dict[str, Any]]:
        """Search for venues without logging the user's location."""
        params = {"searchCriteria": search_criteria, "startDate": start_date}
        if procedure_code:
            params["procedureCode"] = procedure_code
        data = await self._get("/venues", operation="venues", params=params)
        return _response_list(data, "results")

    async def _reconcile_booking(self, payload: dict[str, str]) -> BookingResult:
        """Only positive readback evidence can resolve an uncertain POST."""
        try:
            account = await self.get_account_details()
            appointments = _response_list(account, "appointments")
        except BloodDonorError:
            return _UNKNOWN_BOOKING
        return self._existing_booking(appointments, payload, None) or _UNKNOWN_BOOKING

    def _existing_booking(
        self,
        appointments: list[dict[str, Any]],
        payload: dict[str, str],
        previous: BookingResult | None,
    ) -> BookingResult | None:
        """Check the fresh account state, including after reload or cancellation."""
        cancelled = False
        for appointment in appointments:
            if not _matches_slot(appointment, payload):
                continue
            # A possible duplicate with conflicting donor/session metadata is
            # neither evidence of success nor authorization for another POST.
            if _booking_metadata_conflicts(appointment, payload, self._donor_id):
                return _UNKNOWN_BOOKING
            if payload["procedureCode"] and not appointment.get("procedureCode"):
                return _UNKNOWN_BOOKING
            if appointment.get("status") == "B" and appointment_is_active(appointment):
                return _confirmed_booking(appointment)
            if not appointment_is_cancelled(appointment):
                return _UNKNOWN_BOOKING
            cancelled = True
        if previous is not None and previous.status == "confirmed" and not cancelled:
            # An empty read immediately after success may be propagation delay,
            # not evidence that a previously confirmed booking was cancelled.
            return previous
        return None

    async def _submit_booking(self, payload: dict[str, str]) -> BookingResult:
        """Send one mutation; an ambiguous answer can only be followed by reads."""
        # A concurrent read may have invalidated the token during the disk write.
        token = self._access_token
        if not token:
            raise AuthenticationError()
        try:
            status, data = await self._request(
                "POST",
                "/appointments/book",
                operation="booking",
                token=token,
                payload=payload,
            )
        except (CannotConnect, InvalidResponse):
            return await self._reconcile_booking(payload)
        if status in {401, 403, 429}:
            if status in {401, 403} and self._access_token == token:
                self._access_token = None
            self._check_status(status)
        if (
            status == 200
            and data is not None
            and data.get("status") == "B"
            and appointment_is_active(data)
            and not _booking_metadata_conflicts(data, payload, self._donor_id)
        ):
            return _confirmed_booking(data)
        if status in {400, 404, 409, 410, 422}:
            return _REJECTED_BOOKING
        return await self._reconcile_booking(payload)

    def _make_room_for_attempt(self) -> None:
        """Bound memory without evicting unresolved future submissions."""
        if len(self._booking_attempts) < _MAX_BOOKING_ATTEMPTS:
            return
        today = _utcnow().date().isoformat()
        self._booking_attempts = {
            key: attempt
            for key, attempt in self._booking_attempts.items()
            if attempt.result.status != "rejected" and key[1][:10] >= today
        }
        if len(self._booking_attempts) >= _MAX_BOOKING_ATTEMPTS:
            # Never evict an unknown result merely to permit another write.
            raise BloodDonorError()

    async def async_stop_bookings(self) -> None:
        """Reject stale action references and drain writes before entry reload."""
        self._booking_stopped = True
        async with self._booking_lock:
            pass

    async def _has_durable_attempt(self, key: tuple[str, ...]) -> bool:
        if self._journal is None:
            return False
        try:
            return await self._journal.async_contains(key)
        except JournalUnavailable:
            raise BookingStorageError() from None

    async def _mark_durable_attempt(self, key: tuple[str, ...]) -> None:
        if self._journal is not None:
            try:
                await self._journal.async_update(
                    key, _utcnow().date().isoformat(), present=True
                )
            except JournalUnavailable:
                raise BookingStorageError() from None

    async def _clear_rejected_attempt(self, key: tuple[str, ...]) -> None:
        if self._journal is not None:
            try:
                await self._journal.async_update(
                    key, _utcnow().date().isoformat(), present=False
                )
            except JournalUnavailable:
                # Preserve the pre-write guard on disk rather than risk replay.
                _LOGGER.warning(
                    "Blood Donor booking safety record could not be cleared"
                )

    @staticmethod
    def _validate_booking_start(
        account: dict[str, Any],
        payload: dict[str, str],
        min_days_from_last_appointment: int | None,
    ) -> datetime | None:
        """Check the selected UK slot against the final account snapshot."""
        start = appointment_start(
            {
                "session": {"sessionDate": payload["sessionDate"]},
                "time": payload["sessionTime"],
            }
        )
        now = _utcnow()
        if start is None or start <= now:
            return None
        if min_days_from_last_appointment is not None:
            constraints = planning_constraints(
                account, now, min_days_from_last_appointment
            )
            if (
                not constraints.automatic_booking_allowed
                or start.date() < constraints.earliest_date
            ):
                raise BookingEligibilityError()
        return start

    async def _submit_guarded(
        self, key: tuple[str, ...], payload: dict[str, str], start: datetime
    ) -> BookingResult:
        """Persist uncertainty before sending the only permitted mutation."""
        self._make_room_for_attempt()
        await self._mark_durable_attempt(key)
        # An atomic disk write may take time. Re-check the slot after it.
        if start <= _utcnow() or self._booking_stopped:
            await self._clear_rejected_attempt(key)
            return _EXPIRED_BOOKING if not self._booking_stopped else _REJECTED_BOOKING

        # Record uncertainty before starting the request: cancellation may
        # occur after the server accepts it but before any reply is received.
        attempt = _BookingAttempt(_UNKNOWN_BOOKING, monotonic())
        self._booking_attempts[key] = attempt
        try:
            result = await self._submit_booking(payload)
        except (AuthenticationError, RateLimited):
            # An explicit rejection before the mutation may be retried by
            # a later action after credentials/rate limiting are resolved.
            del self._booking_attempts[key]
            await self._clear_rejected_attempt(key)
            raise
        attempt.result = result
        attempt.completed_at = monotonic()
        if result.status == "rejected":
            await self._clear_rejected_attempt(key)
        return result

    async def book_appointment(
        self,
        *,
        session_id: str,
        session_date: str,
        session_time: str,
        venue_id: str,
        procedure_code: str = "",
        min_days_from_last_appointment: int | None = None,
        max_upcoming: int | None = None,
    ) -> BookingResult:
        """Serialize a single booking submission, preserving ambiguous outcomes.

        When a planner supplies a spacing preference (including zero), verify
        provider eligibility and any requested history on the final account read.
        Explicit direct booking actions retain their existing contract.

        A rejected call can be explicitly retried later. Calls already waiting
        for that same attempt share its result. Unknown submissions remain
        blocked until positive readback. A private write-ahead guard survives
        reloads; a restored marker can only be followed by a read, never a POST.
        Later confirmed calls in this client check fresh state before rebooking.
        """
        started_at = monotonic()
        async with self._booking_lock:
            if self._booking_stopped:
                raise BloodDonorError()
            await self._ensure_login()
            payload = {
                "sessionID": _identifier(session_id),
                "sessionDate": _booking_date(session_date),
                "sessionTime": _booking_time(session_time),
                "venueId": _identifier(venue_id),
                "procedureCode": procedure_code or self._procedure_type,
                "platform": "web",
            }
            # The persisted slot fingerprint must survive payload field changes.
            key = (
                payload["sessionID"],
                payload["sessionDate"],
                payload["sessionTime"],
                payload["venueId"],
                payload["procedureCode"],
            )
            previous = self._booking_attempts.get(key)
            if await self._has_durable_attempt(key) and (
                previous is None or previous.result.status == "rejected"
            ):
                # A restart or changed procedure loses in-memory detail, not
                # the fact that a POST may already have reached the provider.
                return await self._reconcile_booking(payload)
            if previous and previous.result.status == "unknown":
                previous.result = await self._reconcile_booking(payload)
                previous.completed_at = monotonic()
                return previous.result
            if previous and previous.completed_at >= started_at:
                return previous.result

            account = await self.get_account_details()
            if existing := self._existing_booking(
                _response_list(account, "appointments"),
                payload,
                previous.result if previous else None,
            ):
                return existing

            if max_upcoming is not None and not has_booking_capacity(
                normalize_account_data(account), _utcnow(), max_upcoming
            ):
                raise BookingEligibilityError()
            start = self._validate_booking_start(
                account, payload, min_days_from_last_appointment
            )
            if start is None:
                return _EXPIRED_BOOKING
            return await self._submit_guarded(key, payload, start)
