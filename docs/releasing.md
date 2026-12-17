# Release procedure

1. Review the exact pull request commit. Require the minimum/current compatibility
   tests, real HA quality/coverage tests, hassfest and HACS checks to pass.
2. Review dependency-update and vulnerability findings in context. Keep justified
   mitigation records with the audit; do not blanket-ignore a scanner result.
   Require the quality job's fresh Bandit and dependency audit to pass. A verified
   mitigation is not a clean raw scan.
3. Check the configuration UI, reauthentication, entity identity and read-only
   account display on Home Assistant. Do not make a live donation booking as an
   automatic smoke test. Confirm the private booking guard's restart, removal
   and disk-failure regressions pass with synthetic data. Review the changed
   behaviour documented for existing users.
4. Ensure the manifest version has increased and compile every integration module
   as required by `AGENTS.md`. Update release notes with behaviour changes and
   material limitations.
5. Obtain the repository owner's approval before merging and publishing when the
   work is being prepared on their behalf. A prepared version number is not a
   published release or authorization to deploy.
6. Merge the reviewed commit, tag the approved version, and publish the release.
   Verify that the release tag points to the intended commit and that the manifest
   matches it. Confirm that Marketplace or HACS offers the intended version
   before announcing it.

The maintainer should configure protected main with the required checks and review
requirements, and enable private vulnerability reporting. Documentation and workflow
files alone do not enable those repository settings. These administration tasks are
tracked in [issue #20](https://github.com/B-Hartley/blood_donor/issues/20).
