"""Enforce the Home Assistant Silver coverage rule on every integration module."""

import json
from pathlib import Path


def main() -> None:
    """Read coverage.py's unrounded statement and branch totals from the project root."""
    report = json.loads(Path("coverage.json").read_text(encoding="utf-8"))
    if not report["meta"]["branch_coverage"]:
        raise SystemExit("Coverage must include branches")
    modules = sorted(Path("custom_components/blood_donor").rglob("*.py"))
    if not modules:
        raise SystemExit("No integration modules found")
    failures = []
    for path in modules:
        if (record := report["files"].get(path.as_posix())) is None:
            failures.append(f"{path} missing from coverage report")
            continue
        percent = record["summary"]["percent_covered"]
        if path.name in {"config_flow.py", "diagnostics.py"} and percent < 100:
            failures.append(f"{path} needs 100% coverage (got {percent:.6g}%)")
        elif percent <= 95:
            failures.append(f"{path} needs over 95% coverage (got {percent:.6g}%)")
    if failures:
        raise SystemExit("\n".join(failures))
    print(f"Coverage checks passed for {len(modules)} modules.")


if __name__ == "__main__":
    main()
