"""A small, private write-ahead guard for appointment submissions."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from homeassistant.util.file import write_utf8_file_atomic

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_MAX_RECORDS = 64


class JournalUnavailable(Exception):
    """The booking guard could not be read or durably updated."""


def _fingerprint(key: tuple[str, ...]) -> str:
    # Ignore procedure changes for an otherwise identical appointment slot.
    encoded = json.dumps(key[:4], separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


class BookingJournal:
    """Persist slot fingerprints, not credentials or raw provider responses.

    The API serializes all access under its per-account booking lock. The
    atomic HA file helper propagates write failures, unlike Store.async_save.
    A malformed file is not silently replaced with an empty guard.
    """

    def __init__(self, hass: HomeAssistant, path: str) -> None:
        self._hass = hass
        self._path = Path(path)

    def _read(self) -> dict[str, str]:
        try:
            records = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise JournalUnavailable() from None
        if not isinstance(records, dict) or len(records) > _MAX_RECORDS:
            raise JournalUnavailable()
        for key, day in records.items():
            try:
                valid = (
                    re.fullmatch(r"[a-f0-9]{64}", key) is not None
                    and isinstance(day, str)
                    and date.fromisoformat(day).isoformat() == day
                )
            except (TypeError, ValueError):
                valid = False
            if not valid:
                raise JournalUnavailable()
        return records

    def _contains(self, key: tuple[str, ...]) -> bool:
        return _fingerprint(key) in self._read()

    def _update(self, key: tuple[str, ...], today: str, present: bool) -> None:
        records = {
            fingerprint: day
            for fingerprint, day in self._read().items()
            if day >= today
        }
        fingerprint = _fingerprint(key)
        if present:
            if fingerprint not in records and len(records) >= _MAX_RECORDS:
                raise JournalUnavailable()
            records[fingerprint] = key[1][:10]
        else:
            records.pop(fingerprint, None)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            write_utf8_file_atomic(
                str(self._path), json.dumps(records), private=True
            )
        except Exception:
            # Never put a filesystem error or its data in an action response.
            raise JournalUnavailable() from None

    async def async_contains(self, key: tuple[str, ...]) -> bool:
        """Check the durable guard before permitting a new mutation."""
        return await self._hass.async_add_executor_job(self._contains, key)

    async def async_update(
        self, key: tuple[str, ...], today: str, *, present: bool
    ) -> None:
        """Complete an atomic write even if the caller cancels the action."""
        job = self._hass.async_add_executor_job(self._update, key, today, present)
        try:
            await asyncio.shield(job)
        except asyncio.CancelledError:
            # Keep the API booking lock until the executor write has finished.
            await job
            raise

    async def async_remove(self) -> None:
        """Delete the local guard when the corresponding entry is removed."""
        await self._hass.async_add_executor_job(self._path.unlink, True)
