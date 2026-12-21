"""Profile Fish startup through a stub so the host shell is not measured."""

import os
import shlex
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from typing_extensions import override

ROOT = Path(__file__).resolve().parents[2]
FUNCTION = ROOT / "home/dot_config/fish/exact_functions/fish-startup.fish"
FISH = shutil.which("fish")


@unittest.skipUnless(FISH, "fish is required")
class FishStartupTests(unittest.TestCase):
    def __init__(self, methodName: str = "runTest") -> None:
        super().__init__(methodName)
        self.temporary: tempfile.TemporaryDirectory[str]
        self.root: Path
        self.binaries: Path
        self.env: dict[str, str]

    @override
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="fish-startup-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.binaries = self.root / "bin"
        self.binaries.mkdir()
        self.env = {
            **os.environ,
            "HOME": str(self.root),
            "PATH": os.pathsep.join((str(self.binaries), os.environ.get("PATH", ""))),
        }

    def stub_fish(self, body: str):
        path = self.binaries / "fish"
        _ = path.write_text(body)
        path.chmod(0o755)

    def run_startup(self, command: str):
        return subprocess.run(
            [
                str(FISH),
                "--no-config",
                "-c",
                f"source {shlex.quote(str(FUNCTION))}\n{command}",
            ],
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_help_and_unknown_arguments(self):
        help_result = self.run_startup("fish-startup --help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("Usage: fish-startup [-i|--interactive]", help_result.stdout)

        extra = self.run_startup("fish-startup extra")
        self.assertEqual(extra.returncode, 1, extra.stderr)
        self.assertIn("Usage: fish-startup [-i|--interactive]", extra.stderr)

    def test_noninteractive_profile_prints_slowest_row_first(self):
        self.stub_fish(
            textwrap.dedent(
                """\
                #!/bin/sh
                printf '%s\\n' "$*" >> "$HOME/calls"
                profile=
                previous=
                for argument in "$@"; do
                    if [ "$previous" = "--profile-startup" ]; then
                        profile=$argument
                    fi
                    previous=$argument
                done
                if [ -n "$profile" ]; then
                    printf '%s\\n' \\
                        '        20         20 > exit' \\
                        '    300000     300000 ----> command android info sdk' \\
                        'Time (μs)   Sum (μs)  Command' > "$profile"
                fi
                exit 0
                """
            )
        )
        result = self.run_startup("fish-startup")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("mode: non-interactive (-c)", result.stdout)
        self.assertIn("wall:", result.stdout)
        self.assertEqual(result.stdout.count("real "), 5)
        profile_rows = result.stdout.split("profile: ", 1)[1].splitlines()
        self.assertIn("android info sdk", profile_rows[1])
        calls = (self.root / "calls").read_text().splitlines()
        self.assertEqual(len(calls), 6)
        self.assertIn("--profile-startup", calls[0])
        self.assertIn("-c", calls[0])
        self.assertNotIn("-ic", calls[0])

    def test_interactive_flag_uses_interactive_startup(self):
        self.stub_fish(
            textwrap.dedent(
                """\
                #!/bin/sh
                printf '%s\\n' "$*" >> "$HOME/calls"
                exit 0
                """
            )
        )
        result = self.run_startup("fish-startup --interactive")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("mode: interactive (-ic)", result.stdout)
        calls = (self.root / "calls").read_text().splitlines()
        self.assertIn("-ic", calls[0])

    def test_sandbox_denial_skips_the_ranking(self):
        self.stub_fish(
            textwrap.dedent(
                """\
                #!/bin/sh
                printf '%s\\n' "$*" >> "$HOME/calls"
                echo 'fnm_multishells: Operation not permitted' >&2
                exit 0
                """
            )
        )
        result = self.run_startup("fish-startup")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("this sample is invalid", result.stderr)
        self.assertNotIn("wall:", result.stdout)
        calls = (self.root / "calls").read_text().splitlines()
        self.assertEqual(len(calls), 1)
