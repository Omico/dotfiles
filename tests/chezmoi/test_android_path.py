"""Add Android platform-tools without invoking the CLI for a default SDK."""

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
SNIPPET = ROOT / "home/dot_config/fish/exact_conf.d/20-android.fish"
FISH = shutil.which("fish")


@unittest.skipUnless(FISH, "fish is required")
class AndroidPathTests(unittest.TestCase):
    def __init__(self, methodName: str = "runTest") -> None:
        super().__init__(methodName)
        self.temporary: tempfile.TemporaryDirectory[str]
        self.root: Path
        self.binaries: Path
        self.env: dict[str, str]

    @override
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="android-path-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.binaries = self.root / "bin"
        self.binaries.mkdir()
        self.env = {
            **os.environ,
            "HOME": str(self.root),
            "PATH": os.pathsep.join((str(self.binaries), os.environ.get("PATH", ""))),
        }

    def stub_android(self, sdk_path: Path, status: int = 0):
        path = self.binaries / "android"
        _ = path.write_text(
            textwrap.dedent(
                f"""\
                #!/bin/sh
                printf '%s\\n' "$*" >> "$HOME/calls"
                printf '%s\\n' {shlex.quote(str(sdk_path))}
                exit {status}
                """
            )
        )
        path.chmod(0o755)

    def run_snippet(self):
        return subprocess.run(
            [
                str(FISH),
                "--no-config",
                "-c",
                f"source {shlex.quote(str(SNIPPET))}\nprintf '%s\\n' $PATH",
            ],
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_default_macos_sdk_skips_the_cli(self):
        tools = self.root / "Library/Android/sdk/platform-tools"
        tools.mkdir(parents=True)
        custom = self.root / "custom-sdk/platform-tools"
        custom.mkdir(parents=True)
        self.stub_android(custom.parent)
        result = self.run_snippet()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(tools), result.stdout.splitlines())
        self.assertFalse((self.root / "calls").exists())

    def test_default_linux_sdk_skips_the_cli(self):
        tools = self.root / "Android/Sdk/platform-tools"
        tools.mkdir(parents=True)
        self.stub_android(self.root / "custom-sdk")
        result = self.run_snippet()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(tools), result.stdout.splitlines())
        self.assertFalse((self.root / "calls").exists())

    def test_cli_is_used_when_no_default_sdk_exists(self):
        tools = self.root / "custom-sdk/platform-tools"
        tools.mkdir(parents=True)
        self.stub_android(tools.parent)
        result = self.run_snippet()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(tools), result.stdout.splitlines())
        self.assertIn("info sdk", (self.root / "calls").read_text())

    def test_failed_cli_does_not_add_a_path(self):
        missing = self.root / "missing-sdk/platform-tools"
        self.stub_android(missing.parent, status=7)
        result = self.run_snippet()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(str(missing), result.stdout)
