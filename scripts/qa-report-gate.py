#!/usr/bin/env python3
"""Decide whether a qa skill report allows publishing an image.

Reads the results table of qa-results/report.md (the format the qa skill
writes: `| # | Test Case | App | Persona | Result | Notes |`) and prints
GitHub step outputs:

  passed=true|false
  summary=<counts>

The report passes only if it has at least one PASS row and every row is PASS
or INCONCLUSIVE. FAIL, BLOCKED, FLAKY, an unrecognized result, a missing
report, or a missing results table all fail closed.

  scripts/qa-report-gate.py qa-results/report.md >> "$GITHUB_OUTPUT"
"""
import sys
from pathlib import Path

ALLOWED = {"PASS", "INCONCLUSIVE"}
KNOWN = ("INCONCLUSIVE", "BLOCKED", "FLAKY", "FAIL", "PASS")


def cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def classify(cell):
    upper = cell.upper()
    for result in KNOWN:
        if result in upper:
            return result
    return "UNKNOWN"


def results(lines):
    rows = iter(lines)
    for line in rows:
        if not line.lstrip().startswith("|"):
            continue
        header = [c.lower() for c in cells(line)]
        if "result" not in header:
            continue
        col = header.index("result")
        found = []
        for row in rows:
            if not row.lstrip().startswith("|"):
                break
            values = cells(row)
            if all(set(v) <= set("-: ") for v in values):
                continue
            found.append(classify(values[col]) if col < len(values) else "UNKNOWN")
        return found
    return []


def main():
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "qa-results/report.md")
    found = results(path.read_text(encoding="utf-8").splitlines()) if path.is_file() else []
    counts = {r: found.count(r) for r in dict.fromkeys(found)}
    passed = counts.get("PASS", 0) > 0 and set(counts) <= ALLOWED
    summary = ", ".join(f"{r}={n}" for r, n in counts.items()) or "no results table"
    print(f"passed={'true' if passed else 'false'}")
    print(f"summary={summary}")
    print(f"QA gate: {'passed' if passed else 'not passed'} ({summary})", file=sys.stderr)


if __name__ == "__main__":
    main()
