"""Exercise the actual demo CLI, including deterministic fault-injected fixtures."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class DemoCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.environment = os.environ.copy()
        # Deliberately colliding environment identities: the built-in demo
        # must ignore these, generate its own synthetic identities, and pass.
        self.environment.update(
            ALPHA_TOKEN="caller-credential-must-not-appear",
            BETA_TOKEN="caller-credential-must-not-appear",
            LOCAL_API_TOKEN="provider-credential-must-not-appear",
            HTTP_PROXY="http://127.0.0.1:1",
            HTTPS_PROXY="http://127.0.0.1:1",
            PYTHONPATH=str(ROOT / "src"),
        )

    def invoke(self, environment=None):
        return subprocess.run([sys.executable, "-m", "turncheck", "demo"],
                              cwd=self.directory, env=environment or self.environment,
                              capture_output=True, text=True, timeout=30)

    def assert_no_secrets(self, result):
        for marker in ("caller-credential-must-not-appear", "provider-credential-must-not-appear"):
            self.assertNotIn(marker, result.stdout)
            self.assertNotIn(marker, result.stderr)

    def test_demo_runs_real_positive_and_expected_negative_controls(self):
        result = self.invoke()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PASSED: 7/7 executed steps passed; 0 not run.", result.stdout)
        self.assertIn("Negative control: deliberately wrong persisted message count (expected FAIL)", result.stdout)
        self.assertIn("FAIL 03 persisted-messages HTTP 200", result.stdout)
        self.assertIn("assertion_failed #2", result.stdout)
        self.assertIn("FAILED: 2/3 executed steps passed; 4 not run.", result.stdout)
        self.assertIn("DEMO PASSED: seven positive steps passed; expected failure caught at step 3, assertion 2; fixture stopped.", result.stdout)
        self.assert_no_secrets(result)

    def test_two_demo_processes_use_independent_ephemeral_fixtures(self):
        args = [sys.executable, "-m", "turncheck", "demo"]
        processes = []
        try:
            for _ in range(2):
                processes.append(subprocess.Popen(args, cwd=self.directory, env=self.environment,
                                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True))
            for process in processes:
                out, err = process.communicate(timeout=30)
                self.assertEqual(process.returncode, 0, err)
                self.assertIn("DEMO PASSED:", out)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                process.communicate()

    def copied_package(self):
        source = self.directory / "source"
        shutil.copytree(ROOT / "src" / "turncheck", source / "turncheck",
                        ignore=shutil.ignore_patterns("__pycache__"))
        env = self.environment.copy()
        env["PYTHONPATH"] = str(source)
        return source / "turncheck", env

    def test_unexpected_positive_failure_is_not_demo_success(self):
        package, env = self.copied_package()
        resource = package / "_demo_contract.json"
        spec = json.loads(resource.read_text(encoding="utf-8"))
        spec["steps"][0]["expect"]["status"] = 418
        resource.write_text(json.dumps(spec), encoding="utf-8")
        result = self.invoke(env)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("status_mismatch", result.stdout)
        self.assertNotIn("Negative control:", result.stdout)
        self.assertNotIn("DEMO PASSED:", result.stdout)
        self.assertIn("positive control did not pass", result.stderr)
        self.assert_no_secrets(result)

    def test_wrong_negative_failure_is_not_demo_success(self):
        package, env = self.copied_package()
        fixture = package / "_demo_fixture.py"
        source = fixture.read_text(encoding="utf-8")
        marker = '            snapshot = {"id": match.group(1), "messages": list(chat["messages"])}'
        self.assertIn(marker, source)
        # Real fault injection: only the second (negative control) conversation
        # fails with an unrelated HTTP 500, rather than the expected assertion.
        source = source.replace(marker, '            if len(self.server.conversations) > 1:\n'
                                '                return self.reply(500, {"error": "synthetic_failure"})\n' + marker)
        fixture.write_text(source, encoding="utf-8")
        result = self.invoke(env)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("PASSED: 7/7 executed steps passed", result.stdout)
        self.assertIn("FAIL 03 persisted-messages HTTP 500", result.stdout)
        self.assertIn("status_mismatch", result.stdout)
        self.assertNotIn("DEMO PASSED:", result.stdout)
        self.assertIn("expected failure was not caught", result.stderr)
        self.assert_no_secrets(result)

    def test_bundled_contract_matches_public_editable_example(self):
        self.assertEqual((ROOT / "src/turncheck/_demo_contract.json").read_bytes(),
                         (ROOT / "examples/chat-contract.json").read_bytes())


if __name__ == "__main__":
    unittest.main()
