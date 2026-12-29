# Blood Donor for Home Assistant

An unofficial custom integration for the NHS Blood and Transplant
[Blood Donor website](https://my.blood.co.uk/). View appointments, donation credits
and awards, search venues and available slots, and explicitly book an appointment.
It uses the website's cloud API; a working internet connection and an existing
Blood Donor account are required. Website changes can affect this integration.

## Quick install

| Step | Open in your Home Assistant |
| --- | --- |
| **1. Install Blood Donor** in Marketplace. Restart if prompted. | [![Open Blood Donor in Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=B-Hartley&repository=blood_donor&category=integration) |
| **2. Add your account** if setup didn’t open automatically. Sign in with your Blood Donor credentials. | [![Set up Blood Donor in Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=blood_donor) |
| **3. Optional** — Import the [booking blueprint](#booking-blueprint) to plan your next donation. | [![Import blueprint into Home Assistant](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FB-Hartley%2Fblood_donor%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fblood_donor.yaml) |

These buttons open your own Home Assistant instance. If prompted, enter your
Home Assistant URL and confirm the action there. If the repository does not
open, follow the [Marketplace instructions](#marketplace) below.

## Requirements and installation

Home Assistant **2025.1.0 or later** is required. Use the latest patched Home
Assistant release for security; the minimum version is a compatibility baseline.
The test matrix includes Home Assistant 2025.1.0 and 2026.12.2. There are no extra
Python runtime packages: the client uses Home Assistant's managed `aiohttp`
session and Python's standard library.

The account must work at `my.blood.co.uk`. Register and resolve any account access
or eligibility questions through the official service before configuring it here.
This integration is for that service, not other UK nations' donation portals.

### Marketplace

Home Assistant **2026.11 and later** includes the
[Marketplace](https://www.home-assistant.io/integrations/marketplace/).
If you already installed Blood Donor through HACS, Marketplace migrates it
automatically. You can keep your existing account and entities.

1. Open **Settings → Marketplace** and search for **Blood Donor**.
2. If it is missing, choose **Add from link**. Connect GitHub if prompted.
   Paste `https://github.com/B-Hartley/blood_donor` into **GitHub link** and
   select **Add**. If asked for a type, choose **Integration**.
3. Open **Blood Donor**, select **Install**, review the version and confirm.
   Restart Home Assistant if prompted.
4. Continue with [account setup](#account-setup).

### HACS

On Home Assistant **2025.1 through 2026.10** with HACS installed,
[open Blood Donor in HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=B-Hartley&repository=blood_donor&category=integration).
If needed, open **HACS → ⋮ → Custom repositories** and add
`https://github.com/B-Hartley/blood_donor` as an **Integration**.
Download **Blood Donor**, restart Home Assistant and continue with account setup.

### Account setup

Open **Settings → Devices & services → Add integration → Blood Donor**.
Enter the email address and password for your Blood Donor account.

Credentials and the donor identity are checked before the account is added. If
credentials later stop working, use the reauthentication prompt in Devices &
services. Reauthentication retains the account and its existing entities.

### Account settings

| Required field | What to enter |
| --- | --- |
| Email address | The email address you use to sign in at my.blood.co.uk. |
| Password | Your current Blood Donor password. The form masks this field. |

To update a login before a refresh fails, open **Settings → Devices & services →
Blood Donor**, select the account menu and choose **Reconfigure**. Enter the current
credentials for the same donor. The form suggests the email and leaves the password
blank. Older entries without a verified donor ID require the original email until
the first successful login. Add a separate entry for a different donor.

There are no additional account options. Search preferences and automatic
booking consent apply to each action call. They are never saved as account options.

### Manual installation

Copy the repository's `custom_components/blood_donor` directory into
`<config>/custom_components/blood_donor`, restart Home Assistant and follow
[account setup](#account-setup). Use the UI to configure your account.

### Updating to 1.9.0

Restart Home Assistant after updating. Import the [booking blueprint](#booking-blueprint)
separately if you want it. Existing automations keep their current behaviour.

### Updating to 1.8.1

Review automations with `auto_book: true`. When a complete appointment list
contains future bookings, the planner can now apply your spacing preference
even if no completed donation is visible. Preview with `auto_book: false` to
check the date before enabling automatic submissions.

### Updating to 1.8.0

Restart Home Assistant after updating. There are no new account settings or
runtime dependencies. Existing entity IDs and booking responses are unchanged.

### Updating to 1.7.0

Restart Home Assistant after updating. Existing account and entity identifiers
are preserved. The account appears as a service device with a link to the
official website. Check **Settings → System → Repairs** if an older duplicate
account fails to load.

### Updating to 1.6.0

- **Multiple accounts** — select an account in each action or set `config_entry_id`
  in YAML. This now applies even when only one of your accounts is loaded. An
  outage on one account can no longer redirect an action to another donor.
- **Account labels** — new accounts and entries still named after their login
  email use local labels such as `Blood Donor 1`. Custom names and registered
  entity IDs are preserved. If you use several accounts, check the labels in
  Devices & services and give each a recognizable, private name.
- **Device details** — the device model and serial number no longer show blood
  group, date of registration, procedure or donor number. Update any templates
  that read these display fields. The internal donor-based registry IDs stay the same.

### Updating from 1.4.x

Updates retain the donor-based entity unique IDs and existing registered
entity IDs. Legacy entries acquire their verified account identity on their first
successful refresh. A duplicate entry for the same donor is rejected rather than
silently sharing entities. If duplicates already exist, retain the entry used by
your dashboards and automations and remove the duplicate through the UI.

Action names remain the same. Review these deliberate safety changes:

- Actions called by a signed-in user require a Home Assistant administrator.
  System automations remain supported.
- With multiple configured accounts, supply `config_entry_id` explicitly.
- Unknown action fields and invalid dates, times or numbers are rejected.
- Automatic booking requires explicit consent and sufficient provider data.
- A failed action raises an error. Booking responses distinguish rejection from
  an unknown result; an uncertain booking must be checked on the official website.

## Entities and update behaviour

Each account provides six sensors and one calendar. Entity IDs below are examples;
existing user-customized IDs are retained. Select your actual entities in the UI.

| Entity | Meaning |
| --- | --- |
| Next Appointment | UK date of the ongoing or next upcoming active appointment |
| Donation Credit | Donation credits reported by the provider |
| Upcoming Appointments | Number of ongoing and future active appointments |
| Award State | Award state reported by the provider |
| Total Awards | Award count reported by the provider |
| Next Milestone | Next milestone, when both credits and a complete milestone list are known |
| Appointments calendar | Existing appointments, sorted by their actual date and time |

The Next Appointment sensor includes `time`, `date_str`, `procedure`, `venue`,
`address`, `postcode` and, when supplied, `next_possible_appointment`. The last
attribute is the provider's earliest available appointment date; it is not a
medical assessment by this integration. It remains available as an attribute when
there are no bookings. Upcoming Appointments includes `all_appointments`.

Award State includes `achieved_awards`, `show_as_achievement` and `total_credits`.
Next Milestone includes `next_milestone_credits`, `next_milestone_title`,
`current_credits`, `credits_needed` and `progress_percentage` when known.

Routine polling is every 24 hours. Polling becomes hourly from four hours before
an appointment until eight hours after its estimated end. A separate timer wakes
the coordinator at that boundary, so a daily poll cannot skip an approaching
appointment. Old appointments do not keep hourly polling active indefinitely.

Appointment times are interpreted in **Europe/London**, including British Summer
Time; Home Assistant can display calendar events in its configured time zone.
Calendar durations are display estimates retained from earlier versions: 45 minutes
for whole blood, 90 for platelets, and 60 for plasma. They are not a provider promise
about how long your visit will take.

A failed account update makes its entities unavailable and the calendar stops
returning stale events. The coordinator logs each outage and recovery once. If
only awards fail, the healthy account and appointment sensors continue working. Missing or malformed
values remain unknown; they are not converted to zero awards or a completed
milestone. Healthy appointment records remain usable when a neighbouring record
is malformed; a count is unknown if the full list cannot be established.

## Actions

All six actions accept optional `config_entry_id`, the Home Assistant configuration
entry for the account, not a donor number. The action UI provides an account
selector. You can omit it when a single account is configured and loaded. An
unknown, unloaded, wrong-domain or ambiguous target is rejected before any API
request. The selected account's entry ID stays the same across reauthentication
and renaming.

All actions support optional response data using `response_variable` in a script
or automation. Search results and booking outcomes also create an account-scoped
persistent notification. `refresh` returns its success status without a search
notification. API and validation errors appear in the action/automation trace.

| Action | Required fields | Optional fields and defaults |
| --- | --- | --- |
| `blood_donor.refresh` | None | `config_entry_id` |
| `blood_donor.venue_search` | `search_criteria` (postcode or location) | `config_entry_id`, `procedure_code` (all), `start_date` (today), `max_distance` (20 miles, 0–500) |
| `blood_donor.available_appointments` | `venue_id` | `config_entry_id`, `procedure_code` (all), `start_date` (today), `end_date` (90 days after start; maximum range 366 days) |
| `blood_donor.session_slots` | `session_id`, `session_date` | `config_entry_id`, `procedure_code` (all), `venue_id` (otherwise use this account's matching session cache) |
| `blood_donor.book_appointment` | `session_id`, `session_date`, `session_time`, `venue_id` | `config_entry_id`, `procedure_code` (provider default) |
| `blood_donor.booking_helper` | `venue_id` and exactly one of `target_date` or `target_day_of_week` | `config_entry_id`, `target_time` (12:55), `tolerance_hours` (2, range 0–12), `procedure_code` (provider default), `auto_book` (false), `min_days_from_last_appointment` (14 days, range 0–365; personal spacing preference), `max_upcoming` (optional, 1–20) |

Use `YYYY-MM-DD` dates. `session_date` also accepts the existing ISO-midnight
format, for example `2027-01-20T00:00:00`. Slot times accept `T1255`, `12:55` or
`12:55:00`; nonzero seconds and invalid clocks are rejected. Weekdays are English
names, for example `wednesday`. Procedure codes include `WB`, `PLT` and `PLS` when
they are offered by your account/provider. Leaving the code empty uses the default
for booking or an unfiltered search where supported.

### Search, then inspect slots

```yaml
action: blood_donor.available_appointments
data:
  config_entry_id: YOUR_CONFIG_ENTRY_ID
  venue_id: TB78A
  start_date: "2027-01-01"
  end_date: "2027-01-31"
  procedure_code: PLT
response_variable: available
```

Use a returned session ID/date in `blood_donor.session_slots`. Supplying `venue_id`
is recommended when calling it independently. The notification provides a quoted
YAML example with the selected account and actual returned session values.

### Preview the best matching appointment

```yaml
action: blood_donor.booking_helper
data:
  config_entry_id: YOUR_CONFIG_ENTRY_ID
  venue_id: TB78A
  target_day_of_week: wednesday
  target_time: "12:55"
  tolerance_hours: 2
  min_days_from_last_appointment: 14
  auto_book: false
response_variable: suggestion
```

To choose a specific date, replace `target_day_of_week` with `target_date`.
Providing both is an error. Preview is the default and makes no booking request.
The strings `"false"`, `"off"` and `"0"` are treated as false rather than consent.
Set `auto_book: true` only when you intend to create the suggested appointment.

The minimum-days setting is a **personal scheduling preference**. The planner
counts calendar days from the latest active upcoming appointment or, if there
is none, the latest verified completed donation. It also respects the provider's
earliest date. For example, 14 days after a Wednesday booking means the Wednesday
two weeks later at the earliest.

The response field `spacing_from_date` shows the starting date for that interval.
The separate `last_donation_date` remains empty when completion is unknown.
A scheduled booking, a credit change or an ambiguous status code alone cannot
establish a donation. An incomplete appointment list or missing starting date
blocks automatic booking when spacing is enabled.
The integration checks these constraints again immediately before submitting a
booking. A preview explains any missing information. Set the preference to
zero only if you intentionally do not want it applied; provider eligibility is
still required for automatic booking. The official service remains responsible
for accepting an appointment and determining donation eligibility.

### Booking outcomes

Both booking routes use one serialized client operation for the selected donor.
A booking POST is never automatically replayed after a timeout or other ambiguous
response. The client reads the account to look for the requested appointment. If a record
for the same time and venue has conflicting donor, session or procedure details,
the integration reports `unknown` and makes no further submission for that call.

| `status` | Meaning and next step |
| --- | --- |
| `confirmed` | The provider acknowledged booking or a matching booked appointment was found. A later entity-refresh failure does not undo that result. |
| `rejected` | The request was rejected locally (for example, an expired slot) or explicitly by the provider. Check availability and your account before another deliberate attempt. |
| `unknown` | The request may have succeeded, but confirmation is unavailable. Check the official website before taking further action. |

Booking responses include `config_entry_id`, `success`, `status`, `message`,
`appointment` and `error`. Only `confirmed` has `success: true`. If an automation
does not consume a response, rejected or unknown booking outcomes raise an error
after showing the notification. When using `response_variable`, inspect `success`
and `status` before subsequent actions. Preview success describes a found candidate,
not a confirmed booking. For compatibility, confirmed bookings retain the legacy
phrase `Appointment booked successfully`; new automations should use
`status: confirmed` rather than matching human-readable messages.

Identical concurrent bookings share a result. Before sending a booking POST, the
integration writes a private, atomic safety record for the selected account and
slot. A reload or restart does not clear the record. A matching restored record
permits provider readback only, not another POST, even if the requested procedure
has changed. An unreadable safety file or failed write blocks new submissions.
If the provider cannot confirm a restored record (including a cancellation after
a restart), use the official website to verify or manage the appointment. Past
records are pruned on subsequent writes. Explicit removal of the config entry
deletes its guard. Restoring an older backup, removing or editing the storage file,
or changing the account entry can lose the protection. The local guard cannot
guarantee duplicate prevention at the provider. Use the official website to
confirm bookings or cancel appointments.

## Booking blueprint

[![Import blueprint into Home Assistant](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FB-Hartley%2Fblood_donor%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fblood_donor.yaml)

Requires Blood Donor **v1.9.0 or later**. [Install the integration](#quick-install) first.
The blueprint is a separate, optional automation template. To import manually,
open **Settings → Automations & scenes → Blueprints → Import blueprint** and
paste the [GitHub file link](https://github.com/B-Hartley/blood_donor/blob/main/blueprints/automation/blood_donor.yaml). You can also copy the YAML from
the release into `/config/blueprints/automation/B-Hartley/blood_donor.yaml`
and reload automations. Re-import to pick up later blueprint changes.

1. Run `blood_donor.venue_search` for your procedure and copy the desired
   `venue_id`. Create an automation from **Blood Donor • Plan the next donation**.
2. Select the **Donation Credit** sensor for the correct account. Its registry
   entry selects the account even if you renamed the sensor. Choose whole blood
   or platelets, the venue ID and your minimum spacing in calendar days.
3. Choose a weekday, UK time and tolerance. The planner checks one date, the
   first matching weekday on or after both the NHS and personal spacing dates.
   Set tolerance to zero for an exact time. A credit increase triggers one
   search. There is no daily retry or recurring reservation.
4. Set the upcoming appointment limit. The default of one stops the planner
   while any appointment is scheduled. The optional `max_upcoming` action field
   returns `limit_reached` before searching if the refreshed count is unavailable
   or at the limit. A second check immediately before submission blocks a booking
   if another appointment filled the last place.
5. Leave both booking switches off and use **Run actions** to preview.
   **Disable any previous booking automation for that account** before enabling
   automatic booking. A numeric credit increase can then book a real appointment.
   Manual runs still preview unless you also enable the manual booking switch.

For example, a platelet donor could choose Wednesdays every 14 days at 13:00,
and a whole blood donor could choose Saturdays every 112 days at 10:00.
These are scheduling examples. Follow the provider's guidance for your account.

### Optional notifications and calendar copies

Leave the selectors empty for Home Assistant notifications and the existing
read-only Blood Donor calendar. Select notify entities such as Telegram to also
receive results there. Only choose recipients you trust with appointment details.
A manual run identifies itself without needing a previous credit value.

Select writable calendars to add a separate event **only after confirmation**.
The planner returns `appointment.start` with a UK time zone offset. The calendar
title defaults to “Appointment”. Duration defaults to an estimated 45 minutes
for whole blood or 90 for platelets and can be overridden. The blueprint adds
no historical events. Copies do not track rescheduling or cancellation. Use the
built-in calendar for a live view. If a notification or calendar write fails,
check the NHS account and the automation trace before running again. A booking
can succeed even if the following action fails.

## Calendar and automation

Add the Appointments entity to a standard calendar card:

```yaml
type: calendar
entities:
  - calendar.blood_donor_appointments
```

Home Assistant's standard calendar triggers and normal state/template conditions
can be used with these entities. There are no additional integration-specific
triggers or conditions. The calendar is read-only: it displays existing account
appointments and does not itself book appointments. There is no automatic Google
Calendar synchronization provided by this integration.

For a reminder one day before each appointment, paste this into the automation
YAML editor and select your own calendar. Anyone with access to notifications
may see the reminder, so the message omits the venue and donor name.

```yaml
alias: Appointment reminder
triggers:
  - trigger: calendar
    entity_id: calendar.blood_donor_appointments
    event: start
    offset: "-24:00:00"
actions:
  - action: persistent_notification.create
    data:
      message: "Check tomorrow’s appointment details in your account."
mode: queued
```

A calendar reminder depends on Home Assistant knowing about the appointment
before the trigger time. For short-notice bookings, check the provider directly.
You can also use the donation credit and milestone sensors on a private dashboard.

## Privacy, troubleshooting and removal

- **Duplicate account in Repairs** — Identify the working entry and check which
  entities your automations use before deleting the redundant entry. If you
  removed the conflicting entry, reload the one you kept.
- **Awards unavailable** — Check the website and wait for the next refresh.
  Appointment data can still work during an awards outage.
- **Incomplete appointments** — Verify the dates on the official website before
  making a booking. Missing history can prevent a safe recommendation.
- **Diagnostics** — From the account menu select **Download diagnostics**.
  Blood Donor reports the entry state and version, refresh success when loaded,
  and data availability after a successful update. Review the filename and Home
  Assistant system metadata before sharing privately.

Credentials are stored in Home Assistant's configuration entry storage. Donor
information may appear in entity state, history, action responses, persistent
notifications and backups. Logs generated by this integration omit credentials,
tokens, donor identifiers and account responses. Home Assistant can include
entry titles in its own logs. Redact custom labels and older email-based titles
before sharing logs. See [SECURITY.md](SECURITY.md) for permissions and reporting
guidance.

For connection problems, check the official website, internet access and Home
Assistant logs. A credential rejection prompts reauthentication; a temporary
outage is retried by Home Assistant. Rate limiting and malformed provider responses
are reported separately. Avoid rapid automation retry loops and check the official
account after an unknown booking outcome.

To remove an account, open **Settings → Devices & services → Blood Donor**, choose
its entry menu, and select **Delete**. This unloads its entities and cancels its
polling timers. Deleting the integration does not cancel NHS appointments or delete
the NHS account. Review dependent dashboards and automations. To uninstall the
code after removing entries, use **Settings → Marketplace** or HACS on older
versions. For a manual installation, delete `custom_components/blood_donor`.
Restart Home Assistant. Retained recorder history,
backups and persistent notifications follow Home Assistant's own retention rules.

## Quality and development

This custom integration targets the applicable [Home Assistant Platinum
requirements](https://contributors.home-assistant.io/core/quality-scale/rules/).
The [quality checklist](docs/quality-scale.md) records evidence and differences
from core, including branding and the response format for booking outcomes.
Home Assistant classifies the integration as custom.

Install `requirements_test.txt` in a disposable Linux Python 3.14 virtual environment.
HA 2026.12.3 pins Pillow 13.0.0. CI builds only its ImageMath extension with
[upstream fix #10641](https://github.com/python-pillow/Pillow/pull/10641).
The audit still reports CVE-2026-137940 and requires a byte-for-byte match
with an independent rebuild. Remove this temporary step and its audit check
when HA includes the patched Pillow release. Never run this in Home Assistant.
The backport requires bash, curl, patch, GCC and Python development headers.

```sh
bash scripts/pillow_backport.sh install
python -m py_compile custom_components/blood_donor/*.py
ruff check custom_components tests scripts
python -m mypy --strict custom_components/blood_donor
python -m coverage run -m pytest -q
python -m coverage report
python -m coverage json
python scripts/check_coverage.py
python -m bandit -q -r custom_components/blood_donor
python scripts/audit_dependencies.py
```

Portable unit regressions also run with `python -m unittest discover -s tests -v`
on both supported Home Assistant baselines. Tests under `tests/ha/` use the official
`pytest-homeassistant` fixtures and exercise real flows, setup, entities, services
and cleanup. Tests use synthetic data and never send requests to NHS services.
