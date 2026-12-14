# Blood Donor for Home Assistant

An unofficial custom integration for the NHS Blood and Transplant
[Blood Donor website](https://my.blood.co.uk/). View appointments, donation credits
and awards, search venues and available slots, and explicitly book an appointment.
It uses the website's cloud API; a working internet connection and an existing
Blood Donor account are required. Website changes can affect this integration.

## Requirements and installation

Home Assistant **2025.1.0 or later** is required. Use the latest patched Home
Assistant release for security; the minimum version is a compatibility baseline.
The test matrix includes Home Assistant 2025.1.0 and 2026.12.2. There are no extra
Python runtime packages: the client uses Home Assistant's managed `aiohttp`
session and Python's standard library.

The account must work at `my.blood.co.uk`. Register and resolve any account access
or eligibility questions through the official service before configuring it here.
This integration is for that service, not other UK nations' donation portals.

### HACS

1. In HACS, add `https://github.com/B-Hartley/blood_donor` as a custom repository
   of type **Integration**, if it is not already listed.
2. Download **Blood Donor** and restart Home Assistant.
3. Open **Settings → Devices & services → Add integration → Blood Donor**.
4. Enter the email address and password for your Blood Donor account.

Credentials and the donor identity are checked before the account is added. If
credentials later stop working, use the reauthentication prompt in Devices &
services. Reauthentication retains the account and its existing entities.

### Manual installation

Copy the repository's `custom_components/blood_donor` directory into
`<config>/custom_components/blood_donor`, restart Home Assistant, and follow steps
3–4 above. Configuration is through the UI; YAML account configuration is not
supported.

### Updating from 1.4.x

The 1.5.3 changes retain the donor-based entity unique IDs and existing registered
entity IDs. Legacy entries acquire their verified account identity on their first
successful refresh. A duplicate entry for the same donor is rejected rather than
silently sharing entities. If duplicates already exist, retain the entry used by
your dashboards and automations and remove the duplicate through the UI.

Action names remain the same. Review these deliberate safety changes:

- Actions called by a signed-in user require a Home Assistant administrator.
  System automations remain supported.
- With multiple loaded accounts, supply `config_entry_id` explicitly.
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

A failed account update makes its entities unavailable. If only awards fail, the
healthy account and appointment sensors continue working. Missing or malformed
values remain unknown; they are not converted to zero awards or a completed
milestone. Healthy appointment records remain usable when a neighbouring record
is malformed; a count is unknown if the full list cannot be established.

## Actions

All six actions accept optional `config_entry_id`, the Home Assistant configuration
entry for the account, not a donor number. The action UI provides an account
selector. You can omit it when exactly one account is loaded. A missing, unloaded,
wrong-domain or ambiguous target is rejected before any API request.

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
| `blood_donor.booking_helper` | `venue_id` and exactly one of `target_date` or `target_day_of_week` | `config_entry_id`, `target_time` (12:55), `tolerance_hours` (2, range 0–12), `procedure_code` (provider default), `auto_book` (false), `min_days_from_last_appointment` (14 days, range 0–365; personal spacing preference) |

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

The minimum-days setting is a **personal scheduling preference**, not an NHS rule
or a calculated medical donation interval. No appointment is invented as a fallback
when history is missing. Future and cancelled appointments are not treated as
completed donations. Automatic booking is blocked if the information needed to
apply the requested spacing or the provider's eligibility date is unavailable.
These same constraints are checked again against the final account read under the
booking lock, so a change during the search stops the submission. A preview can explain those limitations without booking. Set the preference to
zero only if you intentionally do not want it applied; provider eligibility is
still required for automatic booking. The official service remains responsible
for accepting an appointment and determining donation eligibility.

### Booking outcomes

Both booking routes use one serialized client operation for the selected donor.
A booking POST is never automatically replayed after a timeout or other ambiguous
response. The client reads the account to look for the requested appointment.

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
or changing the account entry can lose the protection. It is not provider-side
idempotency or an absolute guarantee against duplicates. Booking, cancellation and final account verification remain
available on the official website; this integration provides no cancellation action.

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

## Privacy, troubleshooting and removal

Credentials are stored in Home Assistant's configuration entry storage. Donor
information may appear in entity state, history, action responses, persistent
notifications and backups. Do not share unredacted copies publicly. Messages generated by this integration use fixed operational text without
credentials, tokens, donor identifiers or raw account responses. Home Assistant
core may include an entry title in its own logs; the default title is the account
email address, so redact it when sharing logs. See [SECURITY.md](SECURITY.md) for permissions and reporting guidance.

For connection problems, check the official website, internet access and Home
Assistant logs. A credential rejection prompts reauthentication; a temporary
outage is retried by Home Assistant. Rate limiting and malformed provider responses
are reported separately. Avoid rapid automation retry loops and check the official
account after an unknown booking outcome.

To remove an account, open **Settings → Devices & services → Blood Donor**, choose
its entry menu, and select **Delete**. This unloads its entities and cancels its
polling timers. Deleting the integration does not cancel NHS appointments or delete
the NHS account. Review dependent dashboards and automations. To uninstall the
code entirely, remove it through HACS or delete `custom_components/blood_donor`
after removing entries, then restart Home Assistant. Retained recorder history,
backups and persistent notifications follow Home Assistant's own retention rules.

## Quality and development

The project targets the applicable **Home Assistant Bronze quality requirements**.
This is a custom integration; it does not claim an official core Bronze certification.
The [quality checklist](docs/quality-scale.md) maps each rule to implementation and
verification. Audit work is tracked in [issue #22](https://github.com/B-Hartley/blood_donor/issues/22).

Install `requirements_test.txt` in a Python 3.14 virtual environment and run:

```sh
python -m py_compile custom_components/blood_donor/*.py
ruff check custom_components tests scripts
python -m coverage run -m pytest -q
python -m coverage report
python -m coverage report --include='*/config_flow.py' --fail-under=100
python -m bandit -q -r custom_components/blood_donor
python scripts/audit_dependencies.py
```

Portable unit regressions also run with `python -m unittest discover -s tests -v`
on both supported Home Assistant baselines. Tests under `tests/ha/` use the official
`pytest-homeassistant` fixtures and exercise real flows, setup, entities, services
and cleanup. Tests use synthetic data and never send requests to NHS services.
