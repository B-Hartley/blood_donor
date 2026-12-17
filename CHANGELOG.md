# Changelog

## 1.9.0 — 17 December 2026

- Add an optional Home Assistant automation blueprint for whole blood and platelets. Choose a venue, weekday, UK time, tolerance, minimum spacing and appointment limit.
- Preview by default. Automatic booking and manual booking have separate controls. Add optional notify recipients and writable calendar copies for confirmed appointments.
- Check the appointment limit on refresh and again before submission. Include the UK offset in the planner's appointment start time.

## 1.8.1 — 17 December 2026

- Apply personal spacing from the latest active upcoming appointment when planning the next booking, even when completed history is unavailable. Automations with explicit automatic booking enabled can now proceed in this case.
- Report the spacing date separately from completed donations. Recognize explicit completion flags and exclude cancelled appointments.
- Recheck provider eligibility and spacing before submission. Preview remains the default.

Restart Home Assistant after updating. Check existing automatic booking settings and preview the result before enabling new automations.

## 1.8.0 — 17 December 2026

- Check the integration and bundled API client with strict mypy in CI.
- Type the account snapshot, login flows and validation boundaries. Keep the
  same entity identifiers, action responses and minimum Home Assistant version.
- Verify that setup and credential validation use Home Assistant’s shared HTTP
  session. Document the Platinum self-assessment and custom integration limits.

## 1.7.0 — 17 December 2026

- Update sign-in credentials through Reconfigure while keeping the same donor
  account, entity identifiers and automations.
- Add a Repairs warning for duplicate accounts and diagnostics limited to
  operational status. Review Home Assistant metadata before sharing downloads.
- Use Home Assistant translation resources for entity names, icons and errors.
  Link the account device to the official donor website.
- Check translation consistency and require full statement and branch coverage
  for diagnostics and configuration flows. Document the Gold self-assessment,
  troubleshooting and a calendar reminder example.

## 1.6.0 — 14 December 2026

- Require an explicit account for all actions when several accounts are configured,
  even when another account is temporarily unavailable.
- Use numbered default labels and remove personal details from device model and
  serial fields. Preserve custom titles, entity IDs and device identifiers.
- Keep only selected account and booking fields in memory, bound JSON responses
  and check booking confirmations against donor and session details on readback.
- Hide stale calendar events during outages and log account and awards recovery.
- Share availability validation and booking submission across actions. Enforce
  function complexity, full config flow coverage and over 95% coverage per module.
- Retain the existing booking status and response format. Check the official
  website when a booking result is unknown.

## 1.5.3

- Recheck provider eligibility and the requested personal spacing using the
  final account read inside the booking lock, before any automatic booking POST.
- Share the planner's constraints between search and final submission rather
  than duplicating the eligibility logic.
- Add offline regressions for changed eligibility, missing history, changed
  spacing bounds, an eligible request and existing-booking readback.

## 1.5.2 — prepared, superseded

- Preserve the legacy confirmed-booking message alongside the structured status,
  so existing notification automations continue to distinguish booked and unbooked
  appointments.
- Run a fresh static security scan and dependency advisory audit in CI. Retain the
  complete report and fail on skipped scans or unreviewed findings. The four
  previously reviewed orjson metadata findings are accepted only on the exact
  reviewed versions with the Home Assistant runtime replacement verified.

## 1.5.1 — merged, superseded

- Persist a private write-ahead booking safety record across restart/reload.
- Block new booking submissions when the safety record cannot be read or saved.
- Prevent stale references to an unloaded account from issuing a booking.
- Re-check slot expiry after the durable write; prune expired guard records.
- Add offline restart, disk-failure, corruption and cancellation regressions.

This supersedes the unpublished 1.5.0 candidate below.

## 1.5.0 — prepared, superseded

This change implements the integration audit tracked in #22, targeting the
applicable Home Assistant Bronze quality requirements for a custom integration.

### Safety and reliability

- Replace broken timeout contexts with bounded standard-library async requests.
- Validate authentication and account identity; bound GET auth retries, add
  reauthentication, and prevent duplicate or silently switched donor accounts.
- Remove raw account, credential and response content from integration logs/errors.
- Centralize booking with a per-account lock, fresh account checks and distinct
  confirmed/rejected/unknown results. Do not automatically replay booking POSTs.
- Correct boolean consent and exact-date handling in the booking helper. Reject
  conflicting modes, unknown fields and invalid clocks/numbers before requests.
- Require explicit account selection when several accounts are loaded. Preserve
  omitted targets for single-account automations. User-context actions require an
  administrator; system automations continue to work.
- Respect provider eligibility and optional personal spacing. Missing history
  remains unknown and cannot silently authorize automatic booking.

### Home Assistant quality

- Store typed runtime data on the config entry; register actions independently of
  account setup; clear entry timers and caches on unload and failed setup.
- Preserve existing entity identities while using native sensor values and shared
  device metadata. Handle partial/malformed provider data without invented values.
- Order calendar/next appointments by full UK timestamp, and schedule refreshes at
  appointment polling boundaries. Old appointments cannot force hourly polling.
- Add optional structured responses for all six actions, alongside notifications.
- Remove unused runtime dependencies, pin GitHub Actions and minimize permissions.
- Add real Home Assistant flow/lifecycle/service regressions, minimum/current
  compatibility checks and enforced complete config-flow coverage.
- Rewrite installation, removal, action, privacy and eligibility documentation;
  include a 20-rule Bronze checklist and release/security procedures.

See README for the deliberately stricter action validation and booking behaviour.
This version number is prepared for review; it does not indicate deployment or
publication. Official core quality tiers are not claimed for a custom integration.
