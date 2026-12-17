# Blood Donor quality review

Version 1.8.0 targets the [Home Assistant Bronze through Platinum rules](https://contributors.home-assistant.io/core/quality-scale/rules/).
This is a self-assessment of a custom integration. The core team assigns official
quality levels to core integrations. The branding requirement and the booking
response contract below need particular attention when comparing this project with core.

## Platinum

| Rule | Implementation and verification |
| --- | --- |
| [Async dependency](https://contributors.home-assistant.io/core/quality-scale/async-dependency/) | The [bundled client](../custom_components/blood_donor/api.py) awaits aiohttp requests and response reads. It bounds request duration and releases responses on exit. The [booking journal](../custom_components/blood_donor/booking_journal.py) runs disk access in Home Assistant’s executor. |
| [Inject web session](https://contributors.home-assistant.io/core/quality-scale/inject-websession/) | Both setup and credential validation pass the session from `async_get_clientsession(hass)` into the client. [Flow](../tests/ha/test_config_flow.py) and [setup](../tests/ha/test_setup.py) fixtures check session identity. Home Assistant owns its lifetime. |
| [Strict typing](https://contributors.home-assistant.io/core/quality-scale/strict-typing/) | [CI](../.github/workflows/compatibility.yaml) runs strict mypy on the entire integration, including the bundled client. The package ships `py.typed`. The coordinator publishes a typed account snapshot and the platforms share a typed config entry. |

Core maintains a central `.strict-typing` list. This custom repository enforces
strict mode in [pyproject.toml](../pyproject.toml) and CI against the current
test baseline. Both supported versions run the portable runtime tests. The
[compatibility module](../custom_components/blood_donor/compat.py) uses the
schema library selected by Home Assistant at runtime. Provider JSON still
requires runtime validation because the remote API can change.

## Gold

| Rule | Implementation and verification |
| --- | --- |
| `devices` | One service device per verified donor with a stable identifier, provider, model and official account URL. No donor details in the display metadata. |
| `diagnostics` | The [diagnostics provider](../custom_components/blood_donor/diagnostics.py) reports operational flags only. [Tests](../tests/ha/test_setup.py) compare the full integration payload through the HA endpoint after success, failure and unload. |
| `discovery`, `discovery-update-info` | Exempt. The cloud service has no local discovery protocol. Each donor must sign in explicitly. |
| `docs-data-update` | [Update behaviour](../README.md#entities-and-update-behaviour) explains polling, partial responses and availability. |
| `docs-examples`, `docs-use-cases` | [Calendar reminders](../README.md#calendar-and-automation), private dashboards, [venue search and booking previews](../README.md#actions). |
| `docs-known-limitations` | The README covers unofficial API changes, account eligibility, read-only calendar behaviour and uncertain booking outcomes. |
| `docs-supported-devices`, `docs-supported-functions` | The supported service is my.blood.co.uk. No local hardware is required. The README lists all seven entities and supported actions. |
| `docs-troubleshooting` | [Troubleshooting](../README.md#privacy-troubleshooting-and-removal) covers authentication, outages, duplicates, missing data and safe diagnostic sharing. |
| `dynamic-devices`, `stale-devices` | Exempt. An entry represents one account with no child devices. Appointments are calendar events. HA manages device removal with the entry. |
| `entity-category` | All entities present account data. None are configuration or diagnostic controls. |
| `entity-device-class` | Next Appointment uses the date class. Credits, counts and provider award labels have no matching sensor class. |
| `entity-disabled-by-default` | All seven entities serve the primary account use cases and update infrequently through one coordinator. There are no high-volume or diagnostic entities. |
| `entity-translations`, `icon-translations` | [Resource tests](../tests/test_compatibility.py) compare English strings and icon keys. Platform tests verify registered keys, rendered names, units and dates. |
| `exception-translations` | HA errors use translation keys with static messages. Tests check keys against the English catalog and exercise translated failures. |
| `reconfiguration-flow` | Reconfigure and reauthentication share donor verification. [Flow tests](../tests/ha/test_config_flow.py) cover rejected changes and successful updates. |
| `repair-issues` | Duplicate entries trigger a warning with safe removal guidance. Setup and removal clear it. Expired credentials use native reauthentication. |

## Silver

| Rule | Implementation and verification |
| --- | --- |
| `action-exceptions` | Invalid targets and date ranges raise `ServiceValidationError`. Transport, authentication, refresh and storage errors raise `HomeAssistantError`. Booking status compatibility is described below. |
| `config-entry-unloading` | Platform unload must succeed before the client stops bookings. The coordinator cancels timers and clears its cache. [Lifecycle](../tests/test_lifecycle.py) and [HA tests](../tests/ha/test_setup.py) cover unload, reload, partial setup and guard removal. |
| `docs-configuration-parameters` | No options flow. [Account settings](../README.md#account-settings) explains how to update credentials and where action preferences apply. |
| `docs-installation-parameters` | The [setup table](../README.md#account-settings) explains both required fields. |
| `entity-unavailable` | A failed update makes all seven entities unavailable. Calendar queries omit stale data. An awards outage affects only the three award sensors. HA tests check registry states through loss and recovery. |
| `integration-owner` | [Manifest](../custom_components/blood_donor/manifest.json) lists @B-Hartley. |
| `log-when-unavailable` | Home Assistant logs transitions for account refreshes. The [coordinator](../custom_components/blood_donor/coordinator.py) uses `UpdateFailedUnreachable` where available and tracks separate awards transitions. Tests verify one message per transition across repeated polls. |
| `parallel-updates` | Both read-only platforms set `PARALLEL_UPDATES = 0`. The coordinator fetches account data. An independent per-account lock serializes booking submissions. |
| `reauthentication-flow` | Runtime authentication failure starts one reauthentication flow. The flow verifies donor identity before saving credentials and reloading. [Flow tests](../tests/ha/test_config_flow.py) cover recovery, conflicts and legacy entries. |
| `test-coverage` | [CI](../.github/workflows/compatibility.yaml) checks combined statement and branch coverage for [every module](../scripts/check_coverage.py). It requires over 95% in each and 100% in the config flow and diagnostics. |

### Booking outcome compatibility

[Home Assistant's action rule](https://contributors.home-assistant.io/core/quality-scale/action-exceptions/)
calls for exceptions on failures. A caller that does not request response data
receives an error on a rejected or uncertain booking. For existing automations
that request a response, both booking actions retain structured `rejected` and
`unknown` outcomes. Those automations must check `status` before continuing.
This compatibility choice differs from always raising on rejection. A successful
search with no matching slot returns `no_match`.

## Bronze

| Bronze rule | Implementation/evidence |
| --- | --- |
| `action-setup` | All actions register in `async_setup`, including when accounts cannot load. HA setup tests check their availability. |
| `appropriate-polling` | Daily normal polling, hourly appointment window, a timer at window boundaries and complete unload cleanup. Boundary/old-appointment regressions cover the missed-next-day case. |
| `brands` | Local `brand/icon.png` and `brand/icon@2x.png` are included for the custom integration. CI validates repository packaging. This does not claim acceptance into the core brands repository. |
| `common-modules` | Constants, API requests, coordinator, entity metadata, validation and action helpers have clear shared modules. No duplicate booking HTTP implementation remains. |
| `config-flow` | UI credentials, clear errors and reauthentication use Home Assistant's config-entry flow. YAML-only credentials are not advertised. |
| `config-flow-test-coverage` | Real Home Assistant flow tests cover user setup, errors, duplicate accounts, legacy entries and reauthentication. CI requires 100% statement/branch coverage for `config_flow.py`. |
| `dependency-transparency` | README and SECURITY document the local unofficial website client. No additional Python runtime requirements remain. |
| `docs-actions` | README and `services.yaml` describe every action and field, account selection, response data, errors and booking outcomes. |
| `docs-conditions` | Exempt because there are no custom conditions. README describes standard state/template conditions. |
| `docs-high-level-description` | README explains purpose, cloud dependency, unofficial provider relationship and supported service. |
| `docs-installation-instructions` | README includes prerequisites, Marketplace, HACS and manual installation and the account configuration UI. |
| `docs-removal-instructions` | README explains account removal, uninstall, appointment/account retention and Home Assistant history/backups. |
| `docs-triggers` | Exempt because there are no custom triggers. README describes standard calendar triggers. |
| `entity-event-setup` | Entities inherit CoordinatorEntity, which adds/removes coordinator listeners through Home Assistant's lifecycle. Timers belong to the entry's coordinator shutdown. |
| `entity-unique-id` | IDs use the verified donor identity captured at construction. Existing suffixes and registry identities are preserved; lifecycle tests check migration with a renamed entity. |
| `has-entity-name` | Shared entity base sets `_attr_has_entity_name = True`; sensor/calendar names describe their purpose. |
| `runtime-data` | The typed config entry owns its coordinator and per-account session cache. Domain-global account dictionaries are removed. |
| `test-before-configure` | Login validates a token and donor ID before the flow creates an entry; HTTP success with an empty body is rejected. |
| `test-before-setup` | First account refresh succeeds and account identity is checked before platforms/entities are forwarded. Authentication triggers reauth; transient failures trigger setup retry. |
| `unique-config-entry` | Verified donor IDs prevent duplicates across login aliases. Legacy IDs are backfilled after validation; reauth cannot switch the account behind existing entities. |

## Maintenance checks

Ruff checks McCabe complexity with a maximum of 10 per function. Action handlers
are separate from registration. Searches and the planner reuse the same
[availability checks](../custom_components/blood_donor/availability.py). The
planner and direct booking action share submission and refresh handling. The
client separately checks the current account and persists the booking guard
before sending a request.

## Limits and remaining verification

Unit and integration tests are offline and use synthetic provider responses. They
cannot establish that every undocumented provider status/response is represented.
Before releasing, review CI (including hassfest and HACS) and manually check the
configuration UI and read-only account display on a real Home Assistant installation.
Do not use a live appointment booking as an automatic smoke test.

Repository settings such as required checks, branch protection and private security
reporting require maintainer administration outside this code change. They remain
separate from integration quality checks. API contract changes and dependencies
managed by Home Assistant still require ongoing maintenance.

## Source and test evidence

- [Config flow](../custom_components/blood_donor/config_flow.py) and [real flow tests](../tests/ha/test_config_flow.py).
- [Entry lifecycle](../custom_components/blood_donor/__init__.py), [coordinator](../custom_components/blood_donor/coordinator.py), [HA setup tests](../tests/ha/test_setup.py) and [minimum-version cleanup tests](../tests/test_lifecycle.py).
- [Shared API](../custom_components/blood_donor/api.py) and [API regressions](../tests/test_api.py).
- [Action dispatch](../custom_components/blood_donor/services.py), [booking helper](../custom_components/blood_donor/booking_helper.py), [action tests](../tests/test_services.py) and [planner tests](../tests/test_booking_helper.py).
- [Normalization](../custom_components/blood_donor/utils.py), [appointment tests](../tests/test_appointments.py) and [entity/calendar tests](../tests/test_entities.py).
- [Compatibility and coverage gates](../.github/workflows/compatibility.yaml) and [security verification](audit/security-2026-12-14.md).

Use the [development commands](../README.md#quality-and-development) to reproduce
the checks on the revision under review. The dependency check verifies the
[reviewed Home Assistant mitigation](audit/security-2026-12-14.md) in the active
environment. A passing check can still include reviewed metadata findings.
