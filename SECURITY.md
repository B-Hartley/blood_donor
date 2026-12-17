# Security

## Supported versions

Security fixes are provided in the latest release. Use a supported, fully patched
Home Assistant version and check [Home Assistant security alerts](https://alerts.home-assistant.io/).
The integration's minimum compatibility version is not a recommendation to run an
older Home Assistant release.

## Reporting a vulnerability

For a suspected vulnerability, open a [private security advisory](https://github.com/B-Hartley/blood_donor/security/advisories/new)
if GitHub offers private reporting for this repository. If that option is unavailable,
open an issue requesting a private reporting channel **without including the exploit,
credentials, tokens, donor data, or a diagnostic dump**. The maintainer must enable
private vulnerability reporting before the private advisory route can be relied on.

Use synthetic donor details in bug reports and regression tests. Never paste account
responses or screenshots containing another person's information into public issues.

## Data and permissions

The integration stores the supplied login credentials in Home Assistant's config
entry storage and uses Home Assistant's shared HTTPS session. It reads personal
donation and appointment data and can create appointments when explicitly requested.
Normal Home Assistant backups can contain credentials, entity history and notification
content. Protect access to Home Assistant and its backups accordingly.

All integration actions require an administrator when called in a user's context.
Home Assistant's system automations remain supported. Explicit `config_entry_id`
selection is required when multiple accounts are configured, even during an
outage. Only expose entities and dashboards to trusted users. Loading separate
accounts does not create separate user permissions.

Integration logs and errors omit credentials, donor identifiers and response
bodies. Home Assistant may log entry titles. The integration assigns numbered
labels to new accounts and replaces old titles equal to the sign-in email during
setup. Redact personal labels and historical logs before sharing them.

Device details no longer display donor numbers, registration dates or blood groups.
Device identifiers and entity unique IDs still contain the verified donor ID to
preserve existing registry links. The coordinator and booking cache retain selected
fields only. Action results, calendar entries and persistent notifications can
contain appointment locations, dates and times. They are intended for trusted users.

The client disables redirects, enforces request timeouts and limits each decoded
JSON response to 8 MiB. An oversized or malformed booking reply triggers account
readback. The client checks conflicting donor, session and procedure details on
both the original confirmation and subsequent account reads.

Booking requests are serialized per account and are never automatically replayed.
An uncertain booking is reconciled against the account's appointments. When confirmation
is unavailable, check the official Blood Donor website before taking further action.
A private, atomically written file under Home Assistant's storage directory
records a SHA-256 slot fingerprint and session date before any booking POST. It
contains no credentials, tokens, raw provider responses or raw venue/session
identifiers; the date and fingerprint are still account-related metadata. The
guard survives normal restarts and reloads, fails closed if unreadable or unwritable,
and is removed when the config entry is explicitly deleted. Backups or manual file
removal can defeat it; this is not provider-side idempotency. A restored marker
without positive readback must be checked on the official website.

## Diagnostics

The integration builds a small report from operational flags. It excludes login
data, identifiers, labels, raw failures, appointment dates, venues, awards data,
timers and booking records. Downloading it does not contact the donor service.
Home Assistant adds its own system and integration metadata and may include
repair details and an entry identifier in the filename. Review the entire file
and rename it before sharing. Avoid public uploads of unreviewed diagnostics.

## Dependencies and maintenance

There are no additional Python runtime requirements. HTTP and time-zone support use
Home Assistant's managed `aiohttp` dependency and Python's standard library. The NHS
Blood Donor client lives in this repository; it is an unofficial client for
`https://my.blood.co.uk/api/` and does not require an external account library.

GitHub Actions run with read-only repository contents permissions. Third-party actions
are pinned to commit hashes and Dependabot proposes reviewed updates. Test dependencies
are pinned separately in `requirements_test.txt`.

Dependency advisories need triage against the running Home Assistant environment;
a package scanner finding alone does not establish reachability. In particular, Home
Assistant 2026.12.2 ships a startup replacement for `orjson`: assess the active import
path and the official advisory rather than adding arbitrary integration-level pins or
silencing the finding globally. See the [official orjson alert](https://alerts.home-assistant.io/alerts/orjson/).

Maintainers should enable private vulnerability reporting and require the compatibility,
quality, hassfest and HACS checks before merging. Those repository administration
settings are separate from the code in this repository.
