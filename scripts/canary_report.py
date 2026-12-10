"""Read canary-report.json: print the markdown summary, or one number for a workflow step.

    python scripts/canary_report.py canary/canary-report.json            # markdown
    python scripts/canary_report.py canary/canary-report.json --fill-errors   # count of fill errors
    python scripts/canary_report.py canary/canary-report.json --submit-attempts
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from jobhunt.canary import render_markdown  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--fill-errors", action="store_true", help="print the number of fill errors")
    parser.add_argument("--submit-attempts", action="store_true", help="print the number of aborted submits")
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    if args.fill_errors:
        print(report["summary"]["fill_error_count"])
    elif args.submit_attempts:
        print(report["summary"]["submit_attempts"])
    else:
        print(render_markdown(report), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
