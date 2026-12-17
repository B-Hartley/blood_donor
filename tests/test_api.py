"""Exercise the real API client with synthetic HTTP responses only."""

import asyncio
import json
import logging
import traceback
import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import aiohttp

from custom_components.blood_donor import api as api_module
from custom_components.blood_donor.api import (
    AuthenticationError,
    BloodDonorApi,
    BloodDonorError,
    BookingEligibilityError,
    BookingStorageError,
    CannotConnect,
    InvalidResponse,
    RateLimited,
)
from custom_components.blood_donor.booking_journal import (
    BookingJournal,
    JournalUnavailable,
)
from tests.http_fixtures import Response

LOGIN = {
    "accessToken": "test-access-token",
    "refreshToken": "test-refresh-token",
    "accountDetails": {"donorID": "donor-1", "procedureType": "PLT"},
}
ACCOUNT = {"donorID": "donor-1", "procedureType": "PLT", "appointments": []}
BOOKING = {
    "session_id": "SESSION1",
    "session_date": "2026-12-16T00:00:00",
    "session_time": "T1255",
    "venue_id": "VENUE1",
}
APPOINTMENT = {
    "status": "B",
    "time": "T1255",
    "procedureCode": "PLT",
    "session": {
        "sessionId": "SESSION1",
        "sessionDate": "2026-12-16T00:00:00",
        "venue": {"venueId": "VENUE1"},
    },
}


def client(*responses):
    session = SimpleNamespace(request=AsyncMock(side_effect=list(responses)))
    return BloodDonorApi(session, "test-user", "test-password"), session


def account_with(*appointments):
    return Response({**ACCOUNT, "appointments": list(appointments)})


def booking_calls(session):
    return [
        call
        for call in session.request.await_args_list
        if call.args[1].endswith("/appointments/book")
    ]


class ApiReadTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_executes_real_timeout_context_and_validates_identity(self):
        response = Response(LOGIN)
        api, session = client(response)
        self.assertTrue(await api.login())
        self.assertEqual(api.donor_id, "donor-1")
        self.assertEqual(api.procedure_type, "PLT")
        self.assertTrue(response.released)
        request = session.request.await_args
        self.assertEqual(request.args[0], "POST")
        self.assertEqual(request.args[1], "https://my.blood.co.uk/api/auth/v2/login")
        self.assertEqual(
            request.kwargs["json"],
            {
                "username": "test-user",
                "password": "test-password",
                "platform": "web",
                "plasmaLoginAllowed": True,
            },
        )
        self.assertFalse(request.kwargs["allow_redirects"])

    async def test_malformed_login_never_accepts_missing_or_invalid_identity(self):
        malformed = [
            {},
            [],
            {**LOGIN, "accessToken": None},
            {**LOGIN, "accessToken": " \t"},
            {**LOGIN, "accessToken": "token\nheader"},
            {**LOGIN, "accessToken": "token\x00header"},
            {**LOGIN, "accountDetails": None},
            {**LOGIN, "accountDetails": {"donorID": None}},
            {**LOGIN, "accountDetails": {"donorID": True}},
            {**LOGIN, "accountDetails": {"donorID": ""}},
        ]
        for payload in malformed:
            with self.subTest(payload=payload):
                response = Response(payload)
                api, _ = client(response)
                with self.assertRaises(InvalidResponse):
                    await api.login()
                self.assertEqual(api.donor_id, "")
                self.assertIsNone(api._access_token)
                self.assertTrue(response.released)

    async def test_integer_identity_keeps_legacy_string_representation(self):
        api, _ = client(Response({**LOGIN, "accountDetails": {"donorID": 123}}))
        await api.login()
        self.assertEqual(api.donor_id, "123")

    async def test_http_failures_are_distinct_and_do_not_parse_error_bodies(self):
        for status, expected in [
            (401, AuthenticationError),
            (403, AuthenticationError),
            (429, RateLimited),
            (500, CannotConnect),
            (503, CannotConnect),
            (302, InvalidResponse),
            (400, InvalidResponse),
        ]:
            with self.subTest(status=status):
                response = Response({"error": "private upstream body"}, status=status)
                api, _ = client(response)
                with self.assertRaises(expected):
                    await api.login()
                response.read.assert_not_awaited()
                self.assertTrue(response.released)

    async def test_json_and_transport_failures_are_distinct(self):
        invalid_json = Response(b"private upstream data")
        api, _ = client(invalid_json)
        with self.assertRaises(InvalidResponse):
            await api.login()
        self.assertTrue(invalid_json.released)
        api, _ = client(aiohttp.ClientConnectionError("private transport data"))
        with self.assertRaises(CannotConnect):
            await api.login()

    async def test_body_size_and_media_type_checked_before_use(self):
        too_large = Response({**LOGIN, "extra": "x" * 65536})
        wrong_type = Response(LOGIN)
        wrong_type.content_type = "text/html"
        with patch.object(api_module, "_MAX_RESPONSE_BYTES", 65536):
            for response in (too_large, wrong_type):
                api, _ = client(response)
                with self.assertRaises(InvalidResponse):
                    await api.login()
                self.assertTrue(response.released)
                self.assertEqual(api.donor_id, "")
        wrong_type.read.assert_not_awaited()

    async def test_timeout_cancels_body_read_and_releases_response(self):
        response = Response()

        async def stalled_body():
            await asyncio.Event().wait()

        response.read.side_effect = stalled_body
        api, _ = client(response)
        with patch.object(api_module, "_LOGIN_TIMEOUT", 0.01):
            with self.assertRaises(CannotConnect):
                await api.login()
        self.assertTrue(response.released)
        self.assertFalse(api._auth_lock.locked())

    async def test_read_reauth_is_bounded_to_one_retry(self):
        responses = [
            Response(LOGIN),
            Response(status=401),
            Response(LOGIN),
            Response(status=401),
        ]
        api, session = client(*responses)
        with self.assertRaises(AuthenticationError):
            await api.get_account_details()
        self.assertEqual(session.request.await_count, 4)
        self.assertEqual(
            sum(call.args[0] == "GET" for call in session.request.await_args_list), 2
        )
        self.assertTrue(all(response.released for response in responses))

    async def test_concurrent_initial_reads_share_one_login(self):
        session = SimpleNamespace(request=AsyncMock())

        async def request(method, url, **kwargs):
            await asyncio.sleep(0)
            return Response(LOGIN if method == "POST" else {"slots": []})

        session.request.side_effect = request
        api = BloodDonorApi(session, "test-user", "test-password")
        results = await asyncio.gather(
            api.get_slots("S1", "2026-12-16T00:00:00"),
            api.get_slots("S2", "2026-12-16T00:00:00"),
        )
        self.assertEqual(results, [[], []])
        self.assertEqual(
            sum(call.args[0] == "POST" for call in session.request.await_args_list), 1
        )

    async def test_concurrent_expired_reads_share_one_reauthentication(self):
        barrier = asyncio.Barrier(2)
        login_count = 0

        async def request(method, url, **kwargs):
            nonlocal login_count
            if method == "POST":
                login_count += 1
                return Response({**LOGIN, "accessToken": f"token-{login_count}"})
            if kwargs["headers"]["Authorization"] == "Bearer token-1":
                await barrier.wait()
                return Response(status=401)
            return Response({"slots": []})

        session = SimpleNamespace(request=AsyncMock(side_effect=request))
        api = BloodDonorApi(session, "test-user", "test-password")
        await api.login()
        self.assertEqual(
            await asyncio.gather(
                api.get_slots("S1", "date"), api.get_slots("S2", "date")
            ),
            [[], []],
        )
        self.assertEqual(login_count, 2)

    async def test_account_and_reauthentication_cannot_switch_donor(self):
        api, _ = client(Response(LOGIN), Response({**ACCOUNT, "donorID": "donor-2"}))
        with self.assertRaises(AuthenticationError):
            await api.get_account_details()
        self.assertEqual(api.donor_id, "donor-1")
        api, _ = client(
            Response(LOGIN),
            Response(status=401),
            Response({**LOGIN, "accountDetails": {"donorID": "donor-2"}}),
        )
        with self.assertRaises(AuthenticationError):
            await api.get_account_details()
        self.assertEqual(api.donor_id, "donor-1")
        self.assertIsNone(api._access_token)

    async def test_optional_awards_failure_does_not_hide_healthy_account(self):
        for response in [
            Response(status=503),
            Response(status=429),
            Response([]),
            Response(b"invalid json"),
        ]:
            with self.subTest(response=response):
                api, _ = client(Response(LOGIN), Response(ACCOUNT), response)
                result = await api.get_data()
                self.assertEqual(result["donorID"], "donor-1")
                self.assertEqual(result["appointments"], [])
                self.assertIsNone(result["awards"])

    async def test_awards_auth_failure_still_requests_reauthentication(self):
        api, _ = client(
            Response(LOGIN),
            Response(ACCOUNT),
            Response(status=401),
            Response(LOGIN),
            Response(status=401),
        )
        with self.assertRaises(AuthenticationError):
            await api.get_data()

    async def test_search_methods_use_expected_parameters_and_escaped_paths(self):
        api, session = client(
            Response(LOGIN),
            Response({"sessions": [{"sessionId": "S1"}]}),
            Response({"slots": [{"time": "T1255"}]}),
            Response({"results": [{"venue": {"venueId": "V1"}}]}),
        )
        self.assertEqual(
            await api.get_sessions("V/1?x", "start", "end", "PLT"),
            [{"sessionId": "S1"}],
        )
        self.assertEqual(
            await api.get_slots("S/1?x", "date", "WB"), [{"time": "T1255"}]
        )
        self.assertEqual(
            await api.get_venues("synthetic postcode", "date", "PLS"),
            [{"venue": {"venueId": "V1"}}],
        )
        calls = session.request.await_args_list
        self.assertTrue(calls[1].args[1].endswith("/sessions/V%2F1%3Fx"))
        self.assertEqual(
            calls[1].kwargs["params"],
            {"startDate": "start", "endDate": "end", "procedureCode": "PLT"},
        )
        self.assertTrue(calls[2].args[1].endswith("/appointments/S%2F1%3Fx/slots"))
        self.assertEqual(
            calls[2].kwargs["params"], {"sessionDate": "date", "procedureCode": "WB"}
        )
        self.assertEqual(
            calls[3].kwargs["params"],
            {
                "searchCriteria": "synthetic postcode",
                "startDate": "date",
                "procedureCode": "PLS",
            },
        )
        self.assertTrue(all(call.kwargs["allow_redirects"] is False for call in calls))

    async def test_missing_or_malformed_result_lists_are_not_empty_availability(self):
        for payload in [{}, {"slots": None}, {"slots": {}}, {"slots": [None]}]:
            with self.subTest(payload=payload):
                api, _ = client(Response(LOGIN), Response(payload))
                with self.assertRaises(InvalidResponse):
                    await api.get_slots("S1", "date")

    async def test_secret_sentinels_never_enter_logs_or_rendered_exceptions(self):
        sentinel = "NEVER-EXPOSE-SENTINEL"
        payload = {
            "accessToken": sentinel + "-access",
            "refreshToken": sentinel + "-refresh",
            "accountDetails": {"donorID": sentinel + "-donor"},
        }
        api, _ = client(
            Response(payload),
            Response({"donorID": sentinel + "-donor", "private": sentinel}),
            Response(sentinel.encode()),
            Response(status=500, data={"private": sentinel}),
            aiohttp.ClientConnectionError(sentinel),
        )
        api._username = sentinel + "@example.invalid"
        api._password = sentinel + "-password"
        errors = []
        with self.assertLogs(api_module.__name__, level=logging.DEBUG) as captured:
            await api.get_data()
            for _ in range(2):
                try:
                    await api.get_account_details()
                except CannotConnect as error:
                    errors.append("".join(traceback.format_exception(error)))
        self.assertNotIn(sentinel, "\n".join(captured.output + errors))


class ApiBookingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.clock = patch.object(
            api_module, "_utcnow", return_value=datetime(2026, 12, 14, 10, tzinfo=UTC)
        ).start()
        self.addCleanup(patch.stopall)

    async def test_confirmed_booking_uses_single_post_and_canonical_payload(self):
        api, session = client(
            Response(LOGIN), account_with(), Response(APPOINTMENT), account_with()
        )
        result = await api.book_appointment(**BOOKING)
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(result.appointment, APPOINTMENT)
        self.assertEqual(
            booking_calls(session)[0].kwargs["json"],
            {
                "sessionID": "SESSION1",
                "sessionDate": "2026-12-16T00:00:00",
                "sessionTime": "T1255",
                "venueId": "VENUE1",
                "procedureCode": "PLT",
                "platform": "web",
            },
        )
        duplicate = await api.book_appointment(
            **{**BOOKING, "session_time": "12:55", "session_date": "2026-12-16"}
        )
        self.assertEqual(duplicate, result)
        self.assertEqual(len(booking_calls(session)), 1)

    async def test_matching_existing_booking_is_not_submitted_again(self):
        api, session = client(Response(LOGIN), account_with(APPOINTMENT))
        result = await api.book_appointment(**BOOKING)
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(booking_calls(session), [])

    async def test_unknown_existing_booking_status_is_not_resubmitted(self):
        for status in [None, "C", True, {}, []]:
            with self.subTest(status=status):
                api, session = client(
                    Response(LOGIN), account_with({**APPOINTMENT, "status": status})
                )
                self.assertEqual(
                    (await api.book_appointment(**BOOKING)).status, "unknown"
                )
                self.assertEqual(booking_calls(session), [])

    async def test_cancelled_existing_booking_does_not_confirm_new_booking(self):
        api, session = client(
            Response(LOGIN),
            account_with({**APPOINTMENT, "status": "cancelled"}),
            Response(APPOINTMENT),
        )
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "confirmed")
        self.assertEqual(len(booking_calls(session)), 1)

    async def test_confirmed_booking_can_be_rebooked_after_explicit_cancellation(self):
        api, session = client(
            Response(LOGIN),
            account_with(),
            Response(APPOINTMENT),
            account_with({**APPOINTMENT, "isCancelled": True}),
            Response(APPOINTMENT),
        )
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "confirmed")
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "confirmed")
        self.assertEqual(len(booking_calls(session)), 2)

    async def test_explicitly_booked_response_may_omit_optional_metadata(self):
        api, session = client(
            Response(LOGIN), account_with(), Response({"status": "B"})
        )
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "confirmed")
        self.assertEqual(len(booking_calls(session)), 1)

    async def test_contradictory_success_metadata_requires_readback(self):
        variants = [
            {**APPOINTMENT, "time": "T1300"},
            {**APPOINTMENT, "procedureCode": "WB"},
            {**APPOINTMENT, "donorID": "different-donor"},
            {
                **APPOINTMENT,
                "session": {**APPOINTMENT["session"], "sessionId": "OTHER"},
            },
            {
                **APPOINTMENT,
                "session": {**APPOINTMENT["session"], "sessionDate": "2026-12-17"},
            },
            {
                **APPOINTMENT,
                "session": {**APPOINTMENT["session"], "venue": {"venueId": "OTHER"}},
            },
            {**APPOINTMENT, "time": []},
            {**APPOINTMENT, "session": "invalid-session"},
            {**APPOINTMENT, "session": {"venue": "invalid-venue"}},
        ]
        for appointment in variants:
            with self.subTest(appointment=appointment):
                api, session = client(
                    Response(LOGIN),
                    account_with(),
                    Response(appointment),
                    account_with(),
                )
                self.assertEqual(
                    (await api.book_appointment(**BOOKING)).status, "unknown"
                )
                self.assertEqual(len(booking_calls(session)), 1)

    async def test_contradictory_reply_can_be_resolved_by_matching_readback(self):
        api, session = client(
            Response(LOGIN),
            account_with(),
            Response({**APPOINTMENT, "time": "T1300"}),
            account_with(APPOINTMENT),
        )
        result = await api.book_appointment(**BOOKING)
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(result.appointment["time"], "T1255")
        self.assertEqual(len(booking_calls(session)), 1)

    async def test_expired_or_ambiguous_slot_is_rejected_before_post(self):
        for session_date, session_time in [
            ("2026-12-14", "T0959"),
            ("2026-12-14", "T1000"),
            ("2027-03-28", "T0130"),
            ("2027-10-31", "T0130"),
        ]:
            with self.subTest(session_date=session_date, session_time=session_time):
                api, session = client(Response(LOGIN), account_with())
                result = await api.book_appointment(
                    **{
                        **BOOKING,
                        "session_date": session_date,
                        "session_time": session_time,
                    }
                )
                self.assertEqual(result.status, "rejected")
                self.assertIn("No booking request was sent", result.message)
                self.assertEqual(booking_calls(session), [])

    async def test_deadline_is_checked_after_a_slow_preflight(self):
        response = account_with()

        async def slow_account():
            self.clock.return_value = datetime(2026, 12, 16, 13, tzinfo=UTC)
            return json.dumps(ACCOUNT).encode()

        response.read.side_effect = slow_account
        api, session = client(Response(LOGIN), response)
        result = await api.book_appointment(**BOOKING)
        self.assertEqual(result.status, "rejected")
        self.assertEqual(booking_calls(session), [])

    async def test_lost_reply_reconciles_remote_success_without_replay(self):
        api, session = client(
            Response(LOGIN),
            account_with(),
            TimeoutError("private error"),
            account_with(APPOINTMENT),
        )
        result = await api.book_appointment(**BOOKING)
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(len(booking_calls(session)), 1)

    async def test_unknown_booking_remains_blocked_until_positive_readback(self):
        api, session = client(
            Response(LOGIN),
            account_with(),
            TimeoutError(),
            account_with(),
            account_with(),
            account_with(APPOINTMENT),
        )
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "unknown")
        repeated = await api.book_appointment(**BOOKING)
        self.assertEqual(repeated.status, "unknown")
        self.assertIn("Check your appointments", repeated.message)
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "confirmed")
        self.assertEqual(len(booking_calls(session)), 1)

    async def test_malformed_or_server_failure_reply_is_unknown_not_rejected(self):
        for response in [
            Response({}),
            Response([]),
            Response(b"private"),
            Response(status=500),
            Response({"status": "unrecognized"}),
        ]:
            with self.subTest(response=response):
                api, session = client(
                    Response(LOGIN), account_with(), response, account_with()
                )
                result = await api.book_appointment(**BOOKING)
                self.assertEqual(result.status, "unknown")
                self.assertNotIn("private", result.message)
                self.assertEqual(len(booking_calls(session)), 1)
                self.assertTrue(response.released)

    async def test_reconciliation_failure_remains_unknown(self):
        api, _ = client(
            Response(LOGIN), account_with(), TimeoutError(), Response(status=503)
        )
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "unknown")

    async def test_reconciliation_requires_matching_active_appointment(self):
        variants = [
            {**APPOINTMENT, "status": "C"},
            {**APPOINTMENT, "isCancelled": True},
            {**APPOINTMENT, "time": "T1300"},
            {**APPOINTMENT, "procedureCode": "WB"},
            {
                **APPOINTMENT,
                "session": {**APPOINTMENT["session"], "venue": {"venueId": "OTHER"}},
            },
            {
                **APPOINTMENT,
                "session": {
                    **APPOINTMENT["session"],
                    "sessionDate": "2026-12-17T00:00:00",
                },
            },
            {
                **APPOINTMENT,
                "session": {**APPOINTMENT["session"], "sessionId": "OTHER"},
            },
        ]
        for appointment in variants:
            with self.subTest(appointment=appointment):
                api, _ = client(
                    Response(LOGIN),
                    account_with(),
                    TimeoutError(),
                    account_with(appointment),
                )
                self.assertEqual(
                    (await api.book_appointment(**BOOKING)).status, "unknown"
                )

    async def test_confirmed_rejection_is_distinct_and_can_be_explicitly_retried(self):
        api, session = client(
            Response(LOGIN),
            account_with(),
            Response(status=409),
            account_with(),
            Response(APPOINTMENT),
        )
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "rejected")
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "confirmed")
        self.assertEqual(len(booking_calls(session)), 2)

    async def test_booking_auth_and_rate_limit_failures_never_replay_post(self):
        for status, expected in [
            (401, AuthenticationError),
            (403, AuthenticationError),
            (429, RateLimited),
        ]:
            with self.subTest(status=status):
                api, session = client(
                    Response(LOGIN), account_with(), Response(status=status)
                )
                with self.assertRaises(expected):
                    await api.book_appointment(**BOOKING)
                self.assertEqual(len(booking_calls(session)), 1)
                self.assertEqual(session.request.await_count, 3)

    async def test_automatic_booking_requires_fresh_provider_eligibility(self):
        for eligibility in ({}, {"nextPossibleAppointmentDate": "2026-12-17"}):
            with self.subTest(eligibility=eligibility):
                api, session = client(
                    Response(LOGIN), Response({**ACCOUNT, "eligibility": eligibility})
                )
                with self.assertRaises(BookingEligibilityError):
                    await api.book_appointment(
                        **BOOKING, min_days_from_last_appointment=0
                    )
                self.assertEqual(booking_calls(session), [])

    async def test_automatic_booking_rechecks_personal_spacing_and_history(self):
        completed = {
            "status": "completed",
            "session": {"sessionDate": "2026-12-10"},
            "time": "T1255",
        }
        for history in ([], [completed], [{**completed, "status": "B"}]):
            with self.subTest(history=history):
                api, session = client(
                    Response(LOGIN),
                    Response(
                        {
                            **ACCOUNT,
                            "eligibility": {
                                "nextPossibleAppointmentDate": "2026-12-15"
                            },
                            "appointments": history,
                        }
                    ),
                )
                with self.assertRaises(BookingEligibilityError):
                    await api.book_appointment(
                        **BOOKING, min_days_from_last_appointment=14
                    )
                self.assertEqual(booking_calls(session), [])

    async def test_final_account_check_enforces_limit_before_submission(self):
        for item in ({"time": "T0900", "session": {"sessionDate": "2027-01-01"}}, {}):
            api, session = client(Response(LOGIN), account_with(item))
            with self.assertRaises(BookingEligibilityError):
                await api.book_appointment(**BOOKING, max_upcoming=1)
            self.assertEqual(booking_calls(session), [])

    async def test_fresh_future_booking_rechecks_spacing_before_post(self):
        for day in ("2026-12-15", "2026-12-16"):
            earlier = {"status": "B", "time": "T0910", "session": {"sessionDate": day}}
            api, session = client(
                Response(LOGIN),
                Response(
                    {
                        **ACCOUNT,
                        "eligibility": {"nextPossibleAppointmentDate": "2026-12-16"},
                        "appointments": [earlier],
                    }
                ),
                Response(APPOINTMENT),
            )
            if day == "2026-12-15":
                result = await api.book_appointment(
                    **BOOKING, min_days_from_last_appointment=1, max_upcoming=2
                )
                self.assertEqual(result.status, "confirmed")
                self.assertEqual(len(booking_calls(session)), 1)
            else:
                with self.assertRaises(BookingEligibilityError):
                    await api.book_appointment(
                        **BOOKING, min_days_from_last_appointment=1, max_upcoming=2
                    )
                self.assertEqual(booking_calls(session), [])

    async def test_fresh_eligibility_and_history_allow_automatic_booking(self):
        api, session = client(
            Response(LOGIN),
            Response(
                {
                    **ACCOUNT,
                    "eligibility": {"nextPossibleAppointmentDate": "2026-12-15"},
                    "appointments": [
                        {
                            "status": "completed",
                            "session": {"sessionDate": "2026-11-20"},
                            "time": "T1255",
                        }
                    ],
                }
            ),
            Response(APPOINTMENT),
        )
        result = await api.book_appointment(
            **BOOKING, min_days_from_last_appointment=14
        )
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(len(booking_calls(session)), 1)

    async def test_existing_confirmation_does_not_require_a_new_booking(self):
        api, session = client(Response(LOGIN), account_with(APPOINTMENT))
        result = await api.book_appointment(
            **BOOKING, min_days_from_last_appointment=14
        )
        self.assertEqual(result.status, "confirmed")
        self.assertEqual(booking_calls(session), [])

    async def test_preflight_failure_sends_no_booking(self):
        api, session = client(Response(LOGIN), TimeoutError())
        with self.assertRaises(CannotConnect):
            await api.book_appointment(**BOOKING)
        self.assertEqual(booking_calls(session), [])

    async def test_concurrent_bookings_share_success_or_rejection(self):
        for response in [Response(APPOINTMENT), Response(status=409)]:
            with self.subTest(status=response.status):
                entered = asyncio.Event()
                complete = asyncio.Event()

                async def request(method, url, **kwargs):
                    if url.endswith("/auth/v2/login"):
                        return Response(LOGIN)
                    if url.endswith("/account/v2/details"):
                        return account_with()
                    entered.set()
                    await complete.wait()
                    return response

                session = SimpleNamespace(request=AsyncMock(side_effect=request))
                api = BloodDonorApi(session, "test-user", "test-password")
                first = asyncio.create_task(api.book_appointment(**BOOKING))
                await entered.wait()
                second = asyncio.create_task(api.book_appointment(**BOOKING))
                await asyncio.sleep(0)
                complete.set()
                results = await asyncio.gather(first, second)
                self.assertEqual(results[0], results[1])
                self.assertEqual(len(booking_calls(session)), 1)

    async def test_cancellation_releases_lock_but_does_not_allow_replay(self):
        entered = asyncio.Event()

        async def request(method, url, **kwargs):
            if url.endswith("/auth/v2/login"):
                return Response(LOGIN)
            if url.endswith("/account/v2/details"):
                return account_with()
            entered.set()
            await asyncio.Event().wait()

        session = SimpleNamespace(request=AsyncMock(side_effect=request))
        api = BloodDonorApi(session, "test-user", "test-password")
        pending = asyncio.create_task(api.book_appointment(**BOOKING))
        await entered.wait()
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertFalse(api._booking_lock.locked())
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "unknown")
        self.assertEqual(len(booking_calls(session)), 1)

    async def test_booking_locks_and_outcomes_are_per_account(self):
        first, session_one = client(
            Response(LOGIN), account_with(), Response(APPOINTMENT)
        )
        second, session_two = client(
            Response(LOGIN), account_with(), Response(APPOINTMENT)
        )
        result_one, result_two = await asyncio.gather(
            first.book_appointment(**BOOKING), second.book_appointment(**BOOKING)
        )
        self.assertEqual(result_one.status, "confirmed")
        self.assertEqual(result_two.status, "confirmed")
        self.assertEqual(len(booking_calls(session_one)), 1)
        self.assertEqual(len(booking_calls(session_two)), 1)

    async def test_conflicting_readback_never_confirms_or_replays(self):
        for fields in (
            {"donorID": "another-donor"},
            {"session": {**APPOINTMENT["session"], "sessionID": "conflicting"}},
            {"procedureCode": None},
            {"procedureCode": []},
        ):
            with self.subTest(fields=fields):
                account = account_with({**APPOINTMENT, **fields})
                api, session = client(Response(LOGIN), account)
                self.assertEqual(
                    (await api.book_appointment(**BOOKING)).status, "unknown"
                )
                self.assertFalse(booking_calls(session))
                api, session = client(
                    Response(LOGIN), account_with(), TimeoutError(), account
                )
                self.assertEqual(
                    (await api.book_appointment(**BOOKING)).status, "unknown"
                )
                self.assertEqual(len(booking_calls(session)), 1)

    async def test_result_cache_omits_raw_personal_fields(self):
        private = "PRIVATE_ACCOUNT_DETAILS"
        payload = {
            **APPOINTMENT,
            "donorID": "donor-1",
            "email": private,
            "session": {
                **APPOINTMENT["session"],
                "venue": {"venueId": "VENUE1", "address": private},
            },
        }
        api, _ = client(Response(LOGIN), account_with(), Response(payload))
        result = await api.book_appointment(**BOOKING)
        self.assertEqual(result.appointment, APPOINTMENT)
        self.assertNotIn(private, repr(api._booking_attempts))

    async def test_bad_booking_fields_and_malformed_readback(self):
        for fields in (
            {"session_id": ".."},
            {"session_date": "invalid"},
            {"session_time": 1255},
            {"session_time": "25:00"},
        ):
            with self.subTest(fields=fields):
                api, session = client(Response(LOGIN))
                with self.assertRaises(InvalidResponse):
                    await api.book_appointment(**{**BOOKING, **fields})
                self.assertFalse(booking_calls(session))
        api, session = client(
            Response(LOGIN),
            account_with(),
            TimeoutError(),
            account_with({}, {**APPOINTMENT, "time": "invalid"}),
        )
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "unknown")
        self.assertEqual(len(booking_calls(session)), 1)

    async def test_full_cache_retains_unresolved_bookings(self):
        api, session = client(
            Response(LOGIN),
            account_with(),
            TimeoutError(),
            account_with(),
            account_with(),
        )
        with patch.object(api_module, "_MAX_BOOKING_ATTEMPTS", 1):
            self.assertEqual((await api.book_appointment(**BOOKING)).status, "unknown")
            with self.assertRaises(BloodDonorError):
                await api.book_appointment(**{**BOOKING, "session_time": "14:00"})
        self.assertEqual(len(booking_calls(session)), 1)


class DurableBookingTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = str(Path(directory.name) / "guard.json")
        self.hass = SimpleNamespace(
            async_add_executor_job=lambda func, *args: (
                asyncio.get_running_loop().run_in_executor(None, func, *args)
            )
        )
        self.clock = patch.object(
            api_module, "_utcnow", return_value=datetime(2026, 12, 14, 10, tzinfo=UTC)
        ).start()
        self.addCleanup(patch.stopall)

    def make_client(self, *responses):
        session = SimpleNamespace(request=AsyncMock(side_effect=list(responses)))
        journal = BookingJournal(self.hass, self.path)
        return BloodDonorApi(
            session, "test-user", "test-password", journal=journal
        ), session

    async def test_unknown_reply_survives_client_reload(self):
        api, session = self.make_client(
            Response(LOGIN), account_with(), TimeoutError(), account_with()
        )
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "unknown")
        self.assertEqual(len(booking_calls(session)), 1)
        contents = Path(self.path).read_text()
        for value in ("test-password", "test-access-token", "SESSION1", "VENUE1"):
            self.assertNotIn(value, contents)
        restored, session = self.make_client(
            Response(LOGIN), account_with(), account_with(APPOINTMENT)
        )
        self.assertEqual((await restored.book_appointment(**BOOKING)).status, "unknown")
        self.assertEqual(
            (await restored.book_appointment(**BOOKING)).status, "confirmed"
        )
        self.assertEqual(booking_calls(session), [])

    async def test_confirmed_booking_propagation_delay_after_reload(self):
        api, _ = self.make_client(
            Response(LOGIN), account_with(), Response(APPOINTMENT)
        )
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "confirmed")
        restored, session = self.make_client(Response(LOGIN), account_with())
        self.assertEqual((await restored.book_appointment(**BOOKING)).status, "unknown")
        self.assertEqual(booking_calls(session), [])

    async def test_changed_procedure_does_not_bypass_marker(self):
        api, _ = self.make_client(
            Response(LOGIN), account_with(), TimeoutError(), account_with()
        )
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "unknown")
        restored, session = self.make_client(Response(LOGIN), account_with())
        self.assertEqual(
            (await restored.book_appointment(**BOOKING, procedure_code="WB")).status,
            "unknown",
        )
        self.assertEqual(booking_calls(session), [])

    async def test_explicit_rejection_allows_later_retry_after_reload(self):
        api, _ = self.make_client(Response(LOGIN), account_with(), Response(status=409))
        self.assertEqual((await api.book_appointment(**BOOKING)).status, "rejected")
        restored, session = self.make_client(
            Response(LOGIN), account_with(), Response(APPOINTMENT)
        )
        self.assertEqual(
            (await restored.book_appointment(**BOOKING)).status, "confirmed"
        )
        self.assertEqual(len(booking_calls(session)), 1)

    async def test_disk_failure_prevents_post(self):
        api, session = self.make_client(Response(LOGIN), account_with())
        with patch(
            "custom_components.blood_donor.booking_journal.write_utf8_file_atomic",
            side_effect=OSError("synthetic write failure"),
        ):
            with self.assertRaises(BookingStorageError):
                await api.book_appointment(**BOOKING)
        self.assertEqual(booking_calls(session), [])

    async def test_corrupt_guard_fails_closed(self):
        Path(self.path).write_text("{not valid json")
        api, session = self.make_client(Response(LOGIN))
        with self.assertRaises(BookingStorageError):
            await api.book_appointment(**BOOKING)
        self.assertEqual(booking_calls(session), [])

    async def test_unloaded_api_cannot_submit_booking(self):
        api, session = self.make_client()
        await api.async_stop_bookings()
        with self.assertRaises(BloodDonorError):
            await api.book_appointment(**BOOKING)
        session.request.assert_not_awaited()

    async def test_auth_loss_during_disk_write_never_sends_unauthenticated_post(self):
        api, session = self.make_client(Response(LOGIN), account_with())
        original = api._journal.async_update

        async def expire_login(*args, **kwargs):
            await original(*args, **kwargs)
            api._access_token = None

        with patch.object(api._journal, "async_update", side_effect=expire_login):
            with self.assertRaises(AuthenticationError):
                await api.book_appointment(**BOOKING)
        self.assertFalse(booking_calls(session))
        self.assertEqual(json.loads(Path(self.path).read_text()), {})

    async def test_slot_expiry_during_atomic_write_prevents_post(self):
        api, session = self.make_client(Response(LOGIN), account_with())
        original = api._journal.async_update

        async def delayed_update(*args, **kwargs):
            await original(*args, **kwargs)
            if kwargs["present"]:
                self.clock.return_value = datetime(2026, 12, 16, 13, tzinfo=UTC)

        with patch.object(api._journal, "async_update", side_effect=delayed_update):
            self.assertEqual((await api.book_appointment(**BOOKING)).status, "rejected")
        self.assertEqual(booking_calls(session), [])

    async def test_invalid_or_full_guards_block_new_bookings(self):
        valid = "a" * 64
        for records in [
            [],
            {"malformed": "2026-12-16"},
            {valid: "2026-02-30"},
            {valid: []},
            {f"{index:064x}": "2026-12-16" for index in range(64)},
        ]:
            with self.subTest(size=len(records)):
                Path(self.path).write_text(json.dumps(records))
                api, session = self.make_client(Response(LOGIN), account_with())
                with self.assertRaises(BookingStorageError):
                    await api.book_appointment(**BOOKING)
                self.assertFalse(booking_calls(session))
                self.assertEqual(json.loads(Path(self.path).read_text()), records)

    async def test_cancelled_write_holds_booking_lock_until_disk_is_done(self):
        started = asyncio.Event()
        finish = asyncio.get_running_loop().create_future()

        def write_job(func, *args):
            if func.__name__ == "_update":
                started.set()
                return finish
            return asyncio.get_running_loop().run_in_executor(None, func, *args)

        self.hass.async_add_executor_job = write_job
        api, session = self.make_client(Response(LOGIN), account_with())
        booking = asyncio.create_task(api.book_appointment(**BOOKING))
        await asyncio.wait_for(started.wait(), 2)
        booking.cancel()
        await asyncio.sleep(0)
        self.assertTrue(api._booking_lock.locked())
        finish.set_result(None)
        with self.assertRaises(asyncio.CancelledError):
            await booking
        self.assertFalse(api._booking_lock.locked())
        self.assertFalse(booking_calls(session))

    async def test_rejection_cleanup_failure_keeps_durable_guard(self):
        api, session = self.make_client(
            Response(LOGIN), account_with(), Response(status=409)
        )
        update = api._journal.async_update

        async def fail_clear(*args, **kwargs):
            if not kwargs["present"]:
                raise JournalUnavailable("PRIVATE_PATH")
            await update(*args, **kwargs)

        with (
            patch.object(api._journal, "async_update", side_effect=fail_clear),
            self.assertLogs(api_module.__name__, "WARNING") as logs,
        ):
            self.assertEqual((await api.book_appointment(**BOOKING)).status, "rejected")
        self.assertNotIn("PRIVATE_PATH", "".join(logs.output))
        self.assertEqual(len(booking_calls(session)), 1)
        restored, session = self.make_client(Response(LOGIN), account_with())
        self.assertEqual((await restored.book_appointment(**BOOKING)).status, "unknown")
        self.assertFalse(booking_calls(session))
