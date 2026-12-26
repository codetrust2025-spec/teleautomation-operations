"""Exercise the real confirmation shell block with fake public endpoint replies."""
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40


class TestPublicConfirmationDiagnostics(unittest.TestCase):
    def run_probe(self, scenario):
        workflow = (ROOT / ".github/workflows/deploy.yml").read_text()
        step = workflow.split("- name: The public site serves this commit and is healthy", 1)[1]
        script = textwrap.dedent(step.split("run: |\n", 1)[1].split("\n      - name:", 1)[0])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mocked = root / "curl"
            mocked.write_text(textwrap.dedent("""\
                #!/usr/bin/env python3
                import json, os, pathlib, sys
                url = sys.argv[-1]
                if url.endswith('/version'):
                    p = pathlib.Path(os.environ['COUNT'])
                    n = int(p.read_text()) + 1 if p.exists() else 1
                    p.write_text(str(n))
                    scenario = os.environ['SCENARIO']
                    if scenario == 'timeout' or (scenario == 'retry' and n == 1):
                        print('curl: (28) Operation timed out', file=sys.stderr)
                        sys.exit(28)
                    if scenario == 'invalid' and n == 1:
                        print('not JSON')
                    elif scenario == 'wrong':
                        print(json.dumps({'sha': 'b' * 40}))
                    else:
                        print(json.dumps({'sha': os.environ['SHA']}))
                elif url.endswith('/health'):
                    print('{"status":"ok"}')
                else:
                    print('200', end='')
                """))
            mocked.chmod(0o755)
            sleep = root / "sleep"
            sleep.write_text("#!/bin/sh\nexit 0\n")
            sleep.chmod(0o755)
            env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}",
                       SHA=SHA, PUBLIC_URL="https://example.invalid",
                       SCENARIO=scenario, COUNT=str(root / "count"))
            completed = subprocess.run(["bash", "-e", "-c", script], env=env,
                                       text=True, capture_output=True, timeout=20)
            attempts = int((root / "count").read_text())
            return completed, attempts

    def test_transient_network_failure_is_logged_and_retried(self):
        result, attempts = self.run_probe("retry")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(attempts, 2)
        self.assertIn("attempt 1/24: curl exit 28", result.stdout)
        self.assertIn("public: /version", result.stdout)

    def test_persistent_network_failure_remains_a_hard_failure(self):
        result, attempts = self.run_probe("timeout")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(attempts, 24)
        self.assertIn("did not confirm", result.stdout)
        self.assertIn("curl exit 28", result.stdout)

    def test_invalid_response_is_distinguished_from_network_failure(self):
        result, attempts = self.run_probe("invalid")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(attempts, 2)
        self.assertIn("response did not contain a valid commit SHA", result.stdout)

    def test_wrong_commit_still_fails(self):
        result, attempts = self.run_probe("wrong")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(attempts, 24)
        self.assertIn("served SHA " + "b" * 40, result.stdout)


if __name__ == "__main__":
    unittest.main()
