# Blood Donor for Home Assistant

An unofficial integration for the NHS Blood Donor website. View existing
appointments, donation credits and awards, search for venues and slots, and
explicitly book an appointment.

[Open Blood Donor in Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=B-Hartley&repository=blood_donor&category=integration) on Home Assistant 2026.11 or later.
Use HACS on older versions. Install the integration, restart if prompted and
[add your Blood Donor account](https://my.home-assistant.io/redirect/config_flow_start/?domain=blood_donor).

A working Blood Donor account, internet access and Home Assistant 2025.1.0 or later are
required. Use the latest patched Home Assistant release.

Account actions require an administrator when called in a user's context. With
multiple configured accounts, choose an account explicitly. The booking helper previews
by default and cannot determine medical eligibility. Unknown booking outcomes
must be checked on the official website before another booking attempt.

See the [repository README](https://github.com/B-Hartley/blood_donor#quick-install) for installation, all action fields, privacy, calendar
behaviour, update compatibility and removal instructions.
