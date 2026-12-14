# Bronze alignment checklist

This checklist follows the [Home Assistant quality scale](https://contributors.home-assistant.io/core/quality-scale/rules/)
reviewed on 14 December 2026. It describes this custom integration's implementation,
not a core-team certification or a change to Home Assistant's `custom` classification.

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
| `docs-conditions` | No custom conditions: exempt. README describes standard state/template conditions. |
| `docs-high-level-description` | README explains purpose, cloud dependency, unofficial provider relationship and supported service. |
| `docs-installation-instructions` | README includes prerequisites, HACS/manual installation and the account configuration UI. |
| `docs-removal-instructions` | README explains account removal, uninstall, appointment/account retention and Home Assistant history/backups. |
| `docs-triggers` | No custom triggers: exempt. README describes standard calendar triggers. |
| `entity-event-setup` | Entities inherit CoordinatorEntity, which adds/removes coordinator listeners through Home Assistant's lifecycle. Timers belong to the entry's coordinator shutdown. |
| `entity-unique-id` | IDs use the verified donor identity captured at construction. Existing suffixes and registry identities are preserved; lifecycle tests check migration with a renamed entity. |
| `has-entity-name` | Shared entity base sets `_attr_has_entity_name = True`; sensor/calendar names describe their purpose. |
| `runtime-data` | The typed config entry owns its coordinator and per-account session cache. Domain-global account dictionaries are removed. |
| `test-before-configure` | Login validates a token and donor ID before the flow creates an entry; HTTP success with an empty body is rejected. |
| `test-before-setup` | First account refresh succeeds and account identity is checked before platforms/entities are forwarded. Authentication triggers reauth; transient failures trigger setup retry. |
| `unique-config-entry` | Verified donor IDs prevent duplicates across login aliases. Legacy IDs are backfilled after validation; reauth cannot switch the account behind existing entities. |

## Related improvements beyond Bronze

Sensitive data is excluded from errors/logs; account-wide actions check administrator
permissions; booking consent is validated; POST outcomes distinguish confirmed,
rejected and unknown; auth retries are bounded. Sensor native values and calendar
ordering use current APIs. Partial response data is handled without invented values.

## Limits and remaining verification

Unit and integration tests are offline and use synthetic provider responses. They
cannot establish that every undocumented provider status/response is represented.
Before releasing, review CI (including hassfest and HACS) and manually check the
configuration UI and read-only account display on a real Home Assistant installation.
Do not use a live appointment booking as an automatic smoke test.

Repository settings such as required checks, branch protection and private security
reporting require maintainer administration outside this code change. They remain
separate from the integration's Bronze criteria. API contract changes and dependencies
managed by Home Assistant still require ongoing maintenance.

## Source and test evidence

- [Config flow](../custom_components/blood_donor/config_flow.py) and [real flow tests](../tests/ha/test_config_flow.py).
- [Entry lifecycle](../custom_components/blood_donor/__init__.py), [coordinator](../custom_components/blood_donor/coordinator.py), [HA setup tests](../tests/ha/test_setup.py) and [minimum-version cleanup tests](../tests/test_lifecycle.py).
- [Shared API](../custom_components/blood_donor/api.py) and [API regressions](../tests/test_api.py).
- [Action dispatch](../custom_components/blood_donor/services.py), [booking helper](../custom_components/blood_donor/booking_helper.py), [action tests](../tests/test_services.py) and [planner tests](../tests/test_booking_helper.py).
- [Normalization](../custom_components/blood_donor/utils.py), [appointment tests](../tests/test_appointments.py) and [entity/calendar tests](../tests/test_entities.py).
- [Compatibility and coverage gates](../.github/workflows/compatibility.yaml) and [security verification](audit/security-2026-12-14.md).

The merged 1.5.1 candidate passed 148 tests and 171 subtests, with 121 portable
regressions on each supported baseline, 92% combined coverage and 100% config-flow
coverage. Review the exact-commit CI results for subsequent candidates, including
the fresh static-analysis and dependency-advisory gates.
