"""The public command line entry point."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

from . import __version__
from .runner import run
from .scenario import ConfigError, load_scenario


def parser():
    root = argparse.ArgumentParser(
        prog="turncheck",
        description="Run deterministic, ordered agent HTTP/SSE contract checks.",
    )
    root.add_argument("--version", action="version", version=__version__)
    subs = root.add_subparsers(dest="command", required=True)
    for name in ("validate", "check"):
        command = subs.add_parser(name, help="Validate without network traffic" if name == "validate"
                                  else "Run ordered HTTP steps; stop at first failure")
        command.add_argument("scenario", type=Path)
        command.add_argument("--base-url", help="Override scenario origin (never changes between steps)")
        if name == "check":
            command.add_argument("--json", action="store_true", help="Print value-free JSON report")
            command.add_argument("--report", type=Path, help="Also write a value-free JSON report atomically")
    return root


def write_report(path, report):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".turncheck-", delete=False) as stream:
            tmp = Path(stream.name)
            json.dump(report, stream, indent=2)
            stream.write("\n")
        os.replace(tmp, path)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()


def print_report(report):
    for step in report["steps"]:
        status = "PASS" if step["status"] == "passed" else "FAIL"
        http = f" HTTP {step['http_status']}" if "http_status" in step else ""
        print(f"{status} {step['index']:02d} {step['id']}{http} ({step['duration_ms']} ms)")
        for failure in step["failures"]:
            number = failure.get("assertion", failure.get("capture"))
            suffix = f" #{number}" if number is not None else ""
            print(f"  {failure['code']}{suffix}")
    passed = sum(step["status"] == "passed" for step in report["steps"])
    print(f"{report['status'].upper()}: {passed}/{len(report['steps'])} executed steps passed; "
          f"{report['remaining_steps']} not run.")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        spec = load_scenario(args.scenario, args.base_url, check_env=args.command == "check")
        if args.command == "validate":
            print(f"VALID: {spec['id']} ({len(spec['steps'])} ordered steps)")
            return 0
        if args.report is not None and args.report.resolve() == args.scenario.resolve():
            raise ConfigError("report: cannot overwrite the input scenario")
    except (ConfigError, OSError, RecursionError) as error:
        # ConfigError messages refer only to schema fields, not original values.
        print(f"Configuration error: {error if isinstance(error, ConfigError) else 'invalid input'}", file=sys.stderr)
        return 2
    report = run(spec, args.base_url)
    if args.report is not None:
        try:
            write_report(args.report, report)
        except OSError:
            print("Report error: unable to write requested output", file=sys.stderr)
            return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)
    return 0 if report["status"] == "passed" else 1
