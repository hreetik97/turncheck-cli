"""End-to-end CLI control checks using a real loopback HTTP server.

Each test invokes the public module entry point in a separate process. No
HTTP clients, API responses, parser functions or subprocesses are mocked.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


def step(step_id, path, status=200, fmt="json", assertions=None, **extra):
    result = {"id": step_id, "request": {"method": "GET", "path": path},
              "expect": {"status": status, "format": fmt, "assertions": assertions or []}}
    result["expect"].update(extra)
    return result


class RealCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.directory = Path(cls.temp.name)
        cls.environment = os.environ.copy()
        cls.environment.update(
            ALPHA_TOKEN="synthetic-alpha-redaction-sentinel", BETA_TOKEN="synthetic-beta-redaction-sentinel",
            PYTHONPATH=str(ROOT / "src"),
        )
        ready = cls.directory / "port"
        cls.server = subprocess.Popen(
            [sys.executable, str(ROOT / "examples/fixture_server.py"), "--port", "0", "--port-file", str(ready)],
            env=cls.environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.addClassCleanup(cls.stop_server)
        deadline = time.monotonic() + 10
        while not ready.exists():
            if cls.server.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError("local fixture did not become ready")
            time.sleep(0.02)
        cls.origin = f"http://127.0.0.1:{ready.read_text(encoding='ascii')}"

    @classmethod
    def stop_server(cls):
        cls.server.terminate()
        try:
            cls.server.wait(timeout=3)
        except subprocess.TimeoutExpired:
            cls.server.kill()
            cls.server.wait()

    def invoke(self, spec, *args, command="check", environment=None):
        scenario = self.directory / "scenario.json"
        scenario.write_text(json.dumps(spec), encoding="utf-8")
        return subprocess.run(
            [sys.executable, "-m", "turncheck", command, str(scenario), "--base-url", self.origin, *args],
            env=environment or self.environment,
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )

    def assert_report(self, result, status, code=0):
        self.assertEqual(result.returncode, code, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["status"], status)
        for secret in (self.environment["ALPHA_TOKEN"], self.environment["BETA_TOKEN"]):
            self.assertNotIn(secret, result.stdout)
            self.assertNotIn(secret, result.stderr)
        return report

    def build(self, *steps):
        return {"version": 1, "id": "live-control", "steps": list(steps), "timeout_seconds": 5}

    def example(self):
        return json.loads((ROOT / "examples/chat-contract.json").read_text(encoding="utf-8"))

    def test_full_example_live_http_stream_replay_and_tenant_boundary(self):
        out = self.directory / "report.json"
        result = self.invoke(self.example(), "--json", "--report", str(out))
        report = self.assert_report(result, "passed")
        self.assertEqual(len(report["steps"]), 7)
        self.assertEqual(report["remaining_steps"], 0)
        self.assertEqual(json.loads(out.read_text()), report)
        self.assertEqual([row["http_status"] for row in report["steps"]], [201, 200, 200, 200, 409, 404, 200])

    def test_wrong_durable_count_fails_and_stops_without_secret_output(self):
        spec = self.example()
        # Have the server actually persist a secret-shaped synthetic input;
        # then deliberately fail a later assertion against the real response.
        spec["steps"][1]["request"]["body"]["content"] = "{{env.ALPHA_TOKEN}}"
        spec["steps"][2]["expect"]["assertions"][1]["value"] = 99
        out = self.directory / "negative.json"
        result = self.invoke(spec, "--json", "--report", str(out))
        report = self.assert_report(result, "failed", 1)
        self.assertEqual(len(report["steps"]), 3)
        self.assertEqual(report["remaining_steps"], 4)
        self.assertEqual(report["steps"][-1]["failures"], [{"code": "assertion_failed", "assertion": 2}])
        self.assertNotIn(self.environment["ALPHA_TOKEN"], out.read_text())

    def test_missing_and_duplicate_sse_terminal_are_detected(self):
        for path in ("/diagnostics/truncated-sse", "/diagnostics/duplicate-terminal"):
            with self.subTest(path=path):
                spec = self.build(step("bad-stream", path, fmt="sse", terminal_event="done"))
                result = self.assert_report(self.invoke(spec, "--json"), "failed", 1)
                self.assertEqual(result["steps"][0]["failures"], [{"code": "sse_terminal"}])

    def test_default_message_terminal_sentinel(self):
        spec = self.build(step("sentinel", "/diagnostics/sentinel-sse", fmt="sse",
                               terminal_event="message", terminal_data="[DONE]",
                               assertions=[{"pointer": "/events", "op": "length", "value": 2},
                                           {"pointer": "/events/1/data", "op": "eq", "value": "[DONE]"}]))
        self.assert_report(self.invoke(spec, "--json"), "passed")

    def test_response_bounds_and_total_timeout(self):
        too_big = self.build(step("oversize", "/diagnostics/oversize", fmt="text"))
        too_big["max_response_bytes"] = 512
        result = self.assert_report(self.invoke(too_big, "--json"), "failed", 1)
        self.assertEqual(result["steps"][0]["failures"], [{"code": "response_too_large"}])

        slow = self.build(step("slow", "/diagnostics/slow"))
        slow["timeout_seconds"] = 0.4
        start = time.monotonic()
        result = self.assert_report(self.invoke(slow, "--json"), "failed", 1)
        self.assertEqual(result["steps"][0]["failures"], [{"code": "timeout"}])
        self.assertLess(time.monotonic() - start, 1.9)

    def test_expanded_capture_is_bounded_before_request(self):
        large = step("capture", "/diagnostics/oversize", fmt="text")
        large["capture"] = {"large": "/text"}
        second = step("would-request", "/health")
        second["request"]["headers"] = {"X-Expanded": "{{var.large}}{{var.large}}"}
        spec = self.build(large, second)
        result = self.assert_report(self.invoke(spec, "--json"), "failed", 1)
        self.assertEqual(result["steps"][0]["status"], "passed")
        self.assertNotIn("http_status", result["steps"][1])
        self.assertEqual(result["steps"][1]["failures"], [{"code": "request_resolution"}])

    def test_no_redirect_is_followed(self):
        spec = self.build(
            step("redirect", "/diagnostics/redirect", status=302, fmt="empty"),
            step("trap-count", "/diagnostics/trap-count",
                 assertions=[{"pointer": "/json/count", "op": "eq", "value": 0}]),
        )
        self.assert_report(self.invoke(spec, "--json"), "passed")

    def test_overflow_json_and_missing_ne_assertion_fail(self):
        spec = self.build(step("overflow", "/diagnostics/bad-json"))
        result = self.assert_report(self.invoke(spec, "--json"), "failed", 1)
        self.assertEqual(result["steps"][0]["failures"], [{"code": "invalid_json"}])

        spec = self.build(step("missing", "/health",
                               assertions=[{"pointer": "/json/missing", "op": "ne", "value": 5}]))
        result = self.assert_report(self.invoke(spec, "--json"), "failed", 1)
        self.assertEqual(result["steps"][0]["failures"], [{"code": "assertion_failed", "assertion": 1}])

    def test_invalid_origin_capture_and_missing_env_are_preflight_errors(self):
        spec = self.build(step("bad-path", "//external.invalid/resource"))
        self.assertEqual(self.invoke(spec, "--json").returncode, 2)
        spec = self.build(step("bad-capture", "/{{var.not_created}}"))
        self.assertEqual(self.invoke(spec, "--json").returncode, 2)
        spec = self.example()
        env = copy.copy(self.environment)
        env.pop("BETA_TOKEN")
        # validate intentionally checks references, not whether credentials exist.
        self.assertEqual(self.invoke(spec, command="validate", environment=env).returncode, 0)
        self.assertEqual(self.invoke(spec, "--json", environment=env).returncode, 2)


if __name__ == "__main__":
    unittest.main()
