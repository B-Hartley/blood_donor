"""Recheck the test environment without hiding the upstream advisories."""

import json
import subprocess
import sys
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

# Exact versions and advisories reviewed on 2026-12-28. A new version or finding
# must be reviewed rather than silently inheriting the previous exception.
HA_VERSION = "2026.12.3"
ORJSON_VERSION = "3.13.0"
MITIGATED_IDS = frozenset(
    {"PYSEC-2026-4403", "PYSEC-2026-4404", "PYSEC-2026-4405", "PYSEC-2026-4406"}
)


def replacement_active() -> bool:
    """Verify the supported runtime replacement, not just installed metadata."""
    try:
        if version("homeassistant") != HA_VERSION or version("meteorjson") != ORJSON_VERSION:
            return False
        return import_module("orjson") is import_module("meteorjson")
    except (ImportError, PackageNotFoundError):
        return False


def pillow_backport_active() -> bool:
    """Require a byte-for-byte match against a fresh build of the pinned fix."""
    result = subprocess.run(
        ["bash", str(Path(__file__).with_name("pillow_backport.sh")), "verify"],
        check=False,
        timeout=180,
    )
    return result.returncode == 0


def review_report(report: dict, *, patched_runtime: bool) -> tuple[list[str], list[str]]:
    """Separate reviewed metadata findings from new findings and incomplete scans."""
    dependencies = report["dependencies"]
    if not isinstance(dependencies, list) or not dependencies:
        raise ValueError("No dependency scan results")
    mitigated = []
    outstanding = []
    for package in dependencies:
        name = package["name"]
        if "skip_reason" in package:
            outstanding.append(f"{name}: audit skipped")
            continue
        package_version = package["version"]
        for finding in package["vulns"]:
            advisory = finding["id"]
            description = f"{name}=={package_version}: {advisory}"
            if (
                patched_runtime
                and name == "orjson"
                and package_version == ORJSON_VERSION
                and advisory in MITIGATED_IDS
            ):
                mitigated.append(description)
            elif (
                name == "pillow"
                and package_version == "13.0.0"
                and advisory == "CVE-2026-137940"
                and pillow_backport_active()
            ):
                mitigated.append(description)
            else:
                outstanding.append(description)
    return mitigated, outstanding


def main() -> int:
    """Run a fresh audit, retain the complete report, and fail on unreviewed findings."""
    result = subprocess.run(
        [sys.executable, "-m", "pip_audit", "--format=json", "--progress-spinner=off"],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )
    print(result.stderr, file=sys.stderr, end="")
    print(result.stdout, end="\n")
    if result.returncode not in (0, 1):
        return 1
    try:
        mitigated, outstanding = review_report(
            json.loads(result.stdout), patched_runtime=replacement_active()
        )
    except (KeyError, TypeError, ValueError):
        print("Dependency scan incomplete or malformed", file=sys.stderr)
        return 1
    for finding in mitigated:
        print(f"Verified test environment mitigation: {finding}")
    for finding in outstanding:
        print(f"Requires review: {finding}", file=sys.stderr)
    print(f"Reviewed metadata findings: {len(mitigated)}; outstanding: {len(outstanding)}")
    # A failed scanner without an actual reported finding is not a successful audit.
    return int(bool(outstanding) or (result.returncode == 1 and not mitigated))


if __name__ == "__main__":
    sys.exit(main())
