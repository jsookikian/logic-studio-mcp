"""Console entry point. With no arguments, starts the MCP server over stdio."""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import sys
from typing import Any


USAGE = """usage: logic-studio-mcp [serve | doctor [--json] [--strict] | support-bundle [OUTPUT.zip] | --version | --help]

  serve           Start the MCP server over stdio (default).
  doctor          Run read-only setup diagnostics.
  support-bundle  Write a redacted local support bundle.
"""


def _doctor(args: list[str]) -> int:
    unknown = [a for a in args if a not in ("--json", "--strict")]
    if any(a in ("-h", "--help") for a in args):
        print("usage: logic-studio-mcp doctor [--json] [--strict]")
        return 0
    if unknown:
        print(f"unknown doctor arguments: {' '.join(unknown)}", file=sys.stderr)
        return 2
    report: dict[str, Any]
    formatter = None
    if importlib.util.find_spec(__package__ + ".doctor") is not None:
        mod = importlib.import_module(__package__ + ".doctor")
        fn = next((getattr(mod, n) for n in ("doctor", "run_doctor", "run_checks")
                   if callable(getattr(mod, n, None))), None)
        if fn is not None:
            report = fn()
            formatter = getattr(mod, "format_report", None)
        else:
            cli = getattr(mod, "main", None)
            if callable(cli):
                params = inspect.signature(cli).parameters
                result = cli(args) if params else cli()
                return int(result or 0)
            raise RuntimeError("The installed doctor module has no supported entry point")
    else:
        from .support import diagnostics
        base = diagnostics()
        checks = base.get("checks", [])
        report = {**base, "status": "fail" if any(c["status"] == "fail" for c in checks) else "ok"}

    if "--json" in args:
        print(json.dumps(report, indent=2, default=str))
    elif callable(formatter):
        print(formatter(report))
    else:
        for c in report.get("checks", []):
            print(f"{c.get('status', '?').upper():8} {c.get('id', '')}: {c.get('detail', '')}")
    return 1 if report.get("status") == "fail" and ("--strict" in args or formatter is None) else 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("serve", "run"):
        if len(args) > 1:
            print(USAGE, file=sys.stderr)
            return 2
        from . import server
        server.main()
        return 0
    cmd = args[0]
    if cmd in ("-h", "--help", "help"):
        print(USAGE, end="")
        return 0
    if cmd == "--version":
        from importlib.metadata import PackageNotFoundError, version
        try:
            print(version("logic-studio-mcp"))
        except PackageNotFoundError:
            print("unknown")
        return 0
    if cmd == "doctor":
        return _doctor(args[1:])
    if cmd == "support-bundle":
        if len(args) > 2:
            print(USAGE, file=sys.stderr)
            return 2
        from pathlib import Path
        from .support import support_bundle
        out = str(Path(args[1]).expanduser().absolute()) if len(args) == 2 else None
        # Provide the static tool registry without starting the server.
        print(json.dumps(support_bundle(output_path=out), indent=2))
        return 0
    print(f"unknown command: {cmd}\n{USAGE}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
