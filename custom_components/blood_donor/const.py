"""Constants for Blood Donor."""

from datetime import timedelta

from homeassistant.const import Platform

DOMAIN = "blood_donor"
PLATFORMS = [Platform.CALENDAR, Platform.SENSOR]
STANDARD_SCAN_INTERVAL = timedelta(hours=24)
APPOINTMENT_SCAN_INTERVAL = timedelta(hours=1)
APPOINTMENT_POLL_BEFORE = timedelta(hours=4)
APPOINTMENT_POLL_AFTER = timedelta(hours=8)
