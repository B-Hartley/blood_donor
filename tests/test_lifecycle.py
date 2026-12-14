"""Cleanup regressions that also run on the minimum supported Home Assistant."""

import unittest
from datetime import UTC, datetime
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

import custom_components.blood_donor as integration
from custom_components.blood_donor.coordinator import BloodDonorDataUpdateCoordinator


class SetupCleanupTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = TemporaryDirectory()
        self.hass = HomeAssistant(self.directory.name)
        self.entry = SimpleNamespace(
            data={"username": "test-account", "password": "test-password"},
            entry_id="test-entry",
            title="Existing title",
            unique_id="donor-test",
            state=ConfigEntryState.SETUP_IN_PROGRESS,
            async_on_unload=Mock(),
        )
        self.hass.config_entries = SimpleNamespace(
            async_entries=Mock(return_value=[self.entry]),
            async_forward_entry_setups=AsyncMock(
                side_effect=RuntimeError("platform failure")
            ),
        )
        self.api = Mock(
            get_data=AsyncMock(
                return_value={
                    "donorID": "donor-test",
                    "appointments": [
                        {
                            "session": {"sessionDate": "2026-12-15"},
                            "time": "T0900",
                            "status": "B",
                        }
                    ],
                }
            ),
            donor_id="donor-test",
        )
        self.coordinator = BloodDonorDataUpdateCoordinator(
            self.hass, self.api, self.entry
        )
        self.coordinator.session_cache["session"] = {"venue_id": "TEST"}
        self.addCleanup(patch.stopall)
        patch.object(
            integration, "async_get_clientsession", return_value=Mock()
        ).start()
        patch.object(integration, "BloodDonorApi", return_value=self.api).start()
        patch.object(
            integration,
            "BloodDonorDataUpdateCoordinator",
            return_value=self.coordinator,
        ).start()
        patch(
            "custom_components.blood_donor.coordinator.dt_util.utcnow",
            return_value=datetime(2026, 12, 14, 22, tzinfo=UTC),
        ).start()

    async def asyncTearDown(self):
        await self.coordinator.async_shutdown()
        await self.hass.async_block_till_done()
        if executor := getattr(self.hass, "import_executor", None):
            executor.shutdown(wait=True)
        self.directory.cleanup()

    async def test_platform_failure_clears_real_boundary_timer_and_cache(self):
        with patch(
            "custom_components.blood_donor.coordinator.async_track_point_in_utc_time"
        ) as track:
            cancel = track.return_value
            with self.assertRaisesRegex(RuntimeError, "platform failure"):
                await integration.async_setup_entry(self.hass, self.entry)
            track.assert_called_once()
            cancel.assert_called_once()
        self.assertIsNone(self.coordinator._cancel_boundary)
        self.assertEqual(self.coordinator.session_cache, {})
        self.assertTrue(self.coordinator._shutdown_requested)

    async def test_already_queued_boundary_cannot_restart_after_shutdown(self):
        await self.coordinator.async_shutdown()
        with patch.object(
            self.coordinator, "async_request_refresh", new_callable=AsyncMock
        ) as refresh:
            await self.coordinator._async_boundary_reached(datetime.now(UTC))
        refresh.assert_not_awaited()
        self.coordinator._adjust_update_interval(
            {
                "appointments": [
                    {
                        "session": {"sessionDate": "2026-12-15"},
                        "time": "T0900",
                        "status": "B",
                    }
                ]
            }
        )
        self.assertIsNone(self.coordinator._cancel_boundary)

    async def test_unsuccessful_unload_preserves_booking_runtime(self):
        self.hass.config_entries.async_unload_platforms = AsyncMock(return_value=False)
        self.entry.runtime_data = self.coordinator
        self.assertFalse(await integration.async_unload_entry(self.hass, self.entry))
        self.api.async_stop_bookings.assert_not_called()

    async def test_guard_removal_errors_do_not_leak_paths(self):
        with (
            patch.object(
                integration.BookingJournal,
                "async_remove",
                side_effect=OSError("PRIVATE_PATH"),
            ),
            self.assertLogs(integration.__name__, "WARNING") as messages,
        ):
            await integration.async_remove_entry(self.hass, self.entry)
        self.assertNotIn("PRIVATE_PATH", "".join(messages.output))
