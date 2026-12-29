"""Fail closed when CI did not exercise the retained tests or their GUI cases."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GROUPS = {"v201": 152, "v202_additions": 57, "v203_additions": 104,
          "v204_additions": 23, "v205_additions": 60}


def check(report, retained):
    ids = [identifier for group in GROUPS for identifier in retained[group]]
    counts = {group: len(retained[group]) for group in GROUPS}
    if counts != GROUPS or len(ids) != len(set(ids)):
        raise ValueError("retained test inventory changed or contains duplicates")
    records = report["records"]
    names = {row["test"] for row in records}
    missing = sorted(set(ids) - names)
    if missing:
        raise ValueError("missing retained tests: " + ", ".join(missing[:5]))
    if len(names) != len(records) or len(names) != report["tests"]:
        raise ValueError("test identifiers or totals inconsistent")
    expected = {"passed": len(records), "failed": 0, "error": 0, "skipped": 0}
    if report["counts"] != expected or any(r["status"] != "passed" for r in records):
        raise ValueError("complete Linux CI requires every test to pass, including GUI and OCR")
    if report.get("fixture_scope") != "synthetic_only":
        raise ValueError("fixture scope missing")
    return len(ids), len(names)


if __name__ == "__main__":
    def load(path):
        return json.loads((ROOT / path).read_text(encoding="utf-8"))
    baseline, count = check(load("reports/test_results.json"), load("tests/retained_ids.json"))
    print(f"PASS: {baseline} retained tests, {count} total, synthetic offline fixtures")
