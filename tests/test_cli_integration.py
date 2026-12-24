"""End-to-end CLI control checks using a real loopback HTTP server.

Each test invokes the public module entry point in a separate process. No
HTTP clients, API responses, parser functions or subprocesses are mocked.
"""

from __future__ import annotations

import copy
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class StaticHTML(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.tags = []
        self.content = []
        self.attributes = []
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes.extend(attrs)

    def handle_data(self, data):
        self.content.append(data.strip())

    @property
    def body_text(self):
        return " ".join(" ".join(self.content).split())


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

    def assert_static_report(self, source):
        html = StaticHTML(source)
        self.assertNotIn("script", html.tags)
        self.assertNotIn("link", html.tags)
        self.assertNotIn("iframe", html.tags)
        self.assertFalse(any(name in {"src", "href"} for name, _ in html.attributes))
        self.assertIn(("lang", "en"), html.attributes)
        self.assertIn(("name", "viewport"), html.attributes)
        self.assertIn("default-src 'none'", source)
        self.assertNotIn("url(", source.lower())
        for secret in (self.environment["ALPHA_TOKEN"], self.environment["BETA_TOKEN"],
                       self.origin, "/v1/conversations", "Authorization",
                       "hello from a contract check", "acknowledged"):
            self.assertNotIn(secret, source)
        return html.body_text

    def test_html_and_json_reports_match_real_positive_contract(self):
        json_out = self.directory / "positive.json"
        html_out = self.directory / "positive.html"
        html_out.write_text("replace-this-file-atomically")
        result = self.invoke(self.example(), "--json", "--report", str(json_out), "--html-report", str(html_out))
        report = self.assert_report(result, "passed")
        self.assertEqual(json.loads(json_out.read_text()), report)
        source = html_out.read_text(encoding="utf-8")
        text = self.assert_static_report(source)
        self.assertIn("Overall status: Passed", text)
        self.assertIn("Passed 7 Failed 0 Not run 0 Total steps 7", text)
        self.assertIn("7 of 7 steps executed", text)
        for row in report["steps"]:
            self.assertIn(row["id"], text)
            self.assertIn(f'HTTP status {row["http_status"]}', text)
            self.assertIn(f'{row["duration_ms"]} ms', text)
        self.assertNotIn("replace-this-file-atomically", source)
        self.assertEqual(list(self.directory.glob(".turncheck-*")), [])

    def test_html_report_redacts_actual_and_expected_values_on_failed_assertion(self):
        spec = self.example()
        # Actual value is read back from real persisted history; expected
        # secret-shaped value differs. Neither may appear in the HTML.
        spec["steps"][1]["request"]["body"]["content"] = "{{env.ALPHA_TOKEN}}"
        spec["steps"][2]["expect"]["assertions"][1] = {
            "pointer": "/json/messages/0/content", "op": "eq", "value": "{{env.BETA_TOKEN}}"
        }
        out = self.directory / "failed.html"
        result = self.invoke(spec, "--json", "--html-report", str(out))
        report = self.assert_report(result, "failed", 1)
        self.assertEqual(report["remaining_steps"], 4)
        source = out.read_text(encoding="utf-8")
        text = self.assert_static_report(source)
        self.assertIn("Overall status: Failed", text)
        self.assertIn("Passed 2 Failed 1 Not run 4 Total steps 7", text)
        self.assertIn("persisted-messages", text)
        self.assertIn("assertion_failed assertion #2", text)
        self.assertNotIn("replay-same-key", text)
        self.assertNotIn("/json/messages/0/content", source)

    def test_html_transport_failure_uses_unavailable_http_status(self):
        spec = self.build(step("oversize", "/diagnostics/oversize", fmt="text"))
        spec["max_response_bytes"] = 512
        out = self.directory / "transport.html"
        result = self.invoke(spec, "--json", "--html-report", str(out))
        self.assert_report(result, "failed", 1)
        text = self.assert_static_report(out.read_text(encoding="utf-8"))
        self.assertIn("HTTP status Not available", text)
        self.assertIn("response_too_large", text)

    def test_report_path_collisions_are_rejected_before_real_api_side_effects(self):
        spec = self.build(step("would-hit-trap", "/diagnostics/trap"))
        input_path = self.directory / "scenario.json"
        result = self.invoke(spec, "--html-report", str(input_path))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(json.loads(input_path.read_text()), spec)

        same_path = self.directory / "same-output"
        self.assertEqual(self.invoke(spec, "--report", str(same_path),
                                     "--html-report", str(same_path)).returncode, 2)
        self.assertFalse(same_path.exists())

        first = self.directory / "original-report"
        alias = self.directory / "hardlink-report"
        first.write_text("preserve original")
        try:
            os.link(first, alias)
        except OSError:
            pass  # filesystems without hard-link support still exercise exact path collisions
        else:
            self.assertEqual(self.invoke(spec, "--report", str(first), "--html-report", str(alias)).returncode, 2)
            self.assertEqual(first.read_text(), "preserve original")
            self.assertEqual(alias.read_text(), "preserve original")

        linked_input = self.directory / "linked-input"
        try:
            linked_input.symlink_to(input_path)
        except OSError:
            pass
        else:
            self.assertEqual(self.invoke(spec, "--html-report", str(linked_input)).returncode, 2)
            self.assertTrue(linked_input.is_symlink())
            self.assertEqual(json.loads(input_path.read_text()), spec)

        missing = self.directory / "nonexistent" / "report.html"
        self.assertEqual(self.invoke(spec, "--html-report", str(missing)).returncode, 2)
        self.assertFalse(missing.exists())
        self.assertEqual(self.invoke(spec, "--html-report", str(self.directory)).returncode, 2)

        # The live fixture counts GETs to the trap. Invalid output destinations
        # must be caught BEFORE any HTTP request, even a state-mutating endpoint.
        control = self.build(step("trap-count", "/diagnostics/trap-count",
                                  assertions=[{"pointer": "/json/count", "op": "eq", "value": 0}]))
        self.assert_report(self.invoke(control, "--json"), "passed")

    def test_invalid_report_scenario_does_not_create_html(self):
        spec = self.build(step("would-hit-trap", "/diagnostics/trap"))
        spec["id"] = "<script>invalid-public-id</script>"
        out = self.directory / "invalid.html"
        result = self.invoke(spec, "--html-report", str(out))
        self.assertEqual(result.returncode, 2)
        self.assertFalse(out.exists())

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
