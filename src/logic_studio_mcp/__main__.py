"""Command line entry: python -m logic_studio_mcp doctor [--json]"""
from __future__ import annotations

import json
import sys


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print("usage: python -m logic_studio_mcp doctor [--json] [--strict]")
        return 0 if args else 2
    if args[0] != "doctor":
        print(f"unknown command: {args[0]}", file=sys.stderr)
        return 2
    from .doctor import doctor, format_report

    report = doctor()
    if "--json" in args:
        print(json.dumps(report, indent=2, default=str))
    else:
        print(format_report(report))
    if "--strict" in args and report["status"] == "fail":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
