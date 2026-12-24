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
            command.add_argument("--html-report", type=Path, help="Also write a portable value-free HTML report atomically")
    subs.add_parser("demo", help="Run a disposable offline chat contract and expected failing control")
    return root


def check_report_paths(scenario, *outputs):
    """Reject obvious invalid and aliased destinations before any API request."""
    paths = [scenario]
    for path in outputs:
        if path is None:
            continue
        try:
            if not path.parent.is_dir() or (path.exists() and not path.is_file()):
                raise ConfigError("report: output requires an existing directory and a regular file location")
            if path.is_symlink() and not path.exists():
                raise ConfigError("report: dangling output symlink")
            for other in paths:
                if (path.resolve() == other.resolve()
                        or (path.exists() and other.exists() and path.samefile(other))):
                    raise ConfigError("report: outputs must be distinct from the input scenario and each other")
        except (OSError, RuntimeError):
            raise ConfigError("report: unable to resolve output path") from None
        paths.append(path)


def write_output(path, text):
    """Each report file is replaced atomically, independently of other reports."""
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".turncheck-", delete=False) as stream:
            tmp = Path(stream.name)
            stream.write(text)
        os.replace(tmp, path)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()


def write_report(path, report):
    write_output(path, json.dumps(report, indent=2) + "\n")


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
    if args.command == "demo":
        # Imported lazily: ordinary checks do not load the teaching fixture.
        from .demo import run_demo
        return run_demo(print_report)
    try:
        spec = load_scenario(args.scenario, args.base_url, check_env=args.command == "check")
        if args.command == "validate":
            print(f"VALID: {spec['id']} ({len(spec['steps'])} ordered steps)")
            return 0
        check_report_paths(args.scenario, args.report, args.html_report)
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
    if args.html_report is not None:
        try:
            from .html_report import render_html
            write_output(args.html_report, render_html(report))
        except OSError:
            print("Report error: unable to write requested output", file=sys.stderr)
            return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)
    return 0 if report["status"] == "passed" else 1
