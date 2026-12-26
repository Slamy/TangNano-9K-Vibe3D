#!/usr/bin/env python3
"""Fail a command-line Gowin build if its placed timing report violates timing."""

from pathlib import Path
import re
import sys


def check(path):
    report = Path(path).read_text()
    for kind in ("Setup", "Hold"):
        match = re.search(
            r"<Numbers of " + kind + r" Violated Endpoints>:(\d+)", report
        )
        if not match:
            raise ValueError(f"missing {kind.lower()} summary")
        if int(match[1]):
            raise ValueError(f"{match[1]} {kind.lower()} timing violations")
    for title in (
        "3.1.3 Recovery Paths Table",
        "3.1.4 Removal Paths Table",
        "3.2 Minimum Pulse Width Table",
    ):
        match = re.search(
            r"^" + re.escape(title) + r"\s*\n(.*?)(?=^3\.|\Z)",
            report,
            re.M | re.S,
        )
        if not match:
            raise ValueError(f"missing {title}")
        slacks = [
            float(n)
            for n in re.findall(r"^\s*\d+\s+(-?\d+\.\d+)\s", match[1], re.M)
        ]
        if not slacks or min(slacks) < 0:
            raise ValueError(f"{title}: missing paths or negative slack")
    return "PASS placed timing: setup, hold, recovery, removal and pulse width"


if __name__ == "__main__":
    try:
        print(
            check(sys.argv[1] if len(sys.argv) > 1 else "impl/pnr/vibe3d.tr")
        )
    except (OSError, ValueError) as error:
        sys.exit(f"Timing check failed: {error}")
