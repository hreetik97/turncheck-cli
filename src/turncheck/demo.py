"""One-command real HTTP demo using only disposable synthetic loopback state."""

from __future__ import annotations

import copy
from importlib.resources import files
import secrets
import sys
import threading

from ._demo_fixture import FixtureServer
from .runner import run
from .scenario import ConfigError, TOKEN, parse_json, validate


def _synthetic_contract(alpha, beta):
    spec = parse_json(files("turncheck").joinpath("_demo_contract.json").read_text(encoding="utf-8"))
    # Resolve only the fixture's two known identity placeholders in memory.
    # The demo must never read or overwrite a caller's environment variables.
    identities = {"ALPHA_TOKEN": alpha, "BETA_TOKEN": beta}

    def replace(match):
        kind, name = match.groups()
        if kind != "env":
            return match.group()
        if name not in identities:
            raise ConfigError("demo: unexpected environment reference")
        return identities[name]

    def render(value):
        if isinstance(value, str):
            return TOKEN.sub(replace, value)
        if isinstance(value, list):
            return [render(child) for child in value]
        if isinstance(value, dict):
            return {key: render(child) for key, child in value.items()}
        return value

    return render(spec)


def _wrong_count(spec):
    broken = copy.deepcopy(spec)
    # The negative control is deliberately narrow. An unrelated transport error
    # or different assertion failure is NOT a successful demonstration.
    step = broken["steps"][2]
    assertion = step["expect"]["assertions"][1]
    if (step["id"] != "persisted-messages" or assertion != {
            "pointer": "/json/messages", "op": "length", "value": 2}):
        raise ConfigError("demo: bundled negative-control contract changed")
    assertion["value"] = 99
    return broken


def _positive_passed(report):
    return (report["status"] == "passed" and report["remaining_steps"] == 0
            and len(report["steps"]) == 7
            and all(step["status"] == "passed" for step in report["steps"]))


def _negative_caught(report):
    steps = report["steps"]
    return (report["status"] == "failed" and report["remaining_steps"] == 4
            and len(steps) == 3 and all(step["status"] == "passed" for step in steps[:2])
            and steps[2]["id"] == "persisted-messages" and steps[2]["status"] == "failed"
            and steps[2].get("http_status") == 200
            and steps[2]["failures"] == [{"code": "assertion_failed", "assertion": 2}])


def run_demo(print_report):
    """Run positive and deliberately failing controls through the real runner."""
    alpha, beta = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    try:
        spec = _synthetic_contract(alpha, beta)
        broken = _wrong_count(spec)
        with FixtureServer(0, alpha, beta) as server:
            origin = f"http://127.0.0.1:{server.server_address[1]}"
            validate(spec, origin)
            validate(broken, origin)
            thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.05},
                name="turncheck-demo",
                daemon=True,
            )
            thread.start()
            try:
                print("Turncheck demo: disposable local fixture, no provider calls or credentials required.")
                print("\nPositive control: seven-step conversation contract")
                positive = run(spec, origin)
                print_report(positive)
                if not _positive_passed(positive):
                    print("DEMO FAILED: positive control did not pass.", file=sys.stderr)
                    return 1

                print("\nNegative control: deliberately wrong persisted message count (expected FAIL)")
                negative = run(broken, origin)
                print_report(negative)
                if not _negative_caught(negative):
                    print("DEMO FAILED: expected failure was not caught at step 3, assertion 2.", file=sys.stderr)
                    return 1
            finally:
                server.shutdown()
                thread.join()
        print("\nDEMO PASSED: seven positive steps passed; expected failure caught at step 3, assertion 2; fixture stopped.")
        return 0
    except KeyboardInterrupt:
        print("Demo interrupted; fixture stopped.", file=sys.stderr)
        return 130
    except (ConfigError, OSError, ValueError, KeyError, IndexError, TypeError, RecursionError):
        print("DEMO FAILED: unable to run the bundled local contract.", file=sys.stderr)
        return 1
