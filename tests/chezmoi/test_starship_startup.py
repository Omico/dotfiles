"""Initialize Starship only for interactive Fish shells."""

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
SNIPPET = ROOT / "home/dot_config/fish/exact_conf.d/99-starship.fish"
FISH = shutil.which("fish")


@unittest.skipUnless(FISH, "fish is required")
class StarshipStartupTests(unittest.TestCase):
    def __init__(self, methodName: str = "runTest") -> None:
        super().__init__(methodName)
        self.temporary: tempfile.TemporaryDirectory[str]
        self.root: Path
        self.binaries: Path
        self.env: dict[str, str]

    @override
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="starship-startup-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.binaries = self.root / "bin"
        self.binaries.mkdir()
        self.env = {
            **os.environ,
            "HOME": str(self.root),
            "PATH": os.pathsep.join((str(self.binaries), os.environ.get("PATH", ""))),
        }
        stub = self.binaries / "starship"
        _ = stub.write_text(
            textwrap.dedent(
                """\
                #!/bin/sh
                printf '%s\\n' "$*" >> "$HOME/calls"
                """
            )
        )
        stub.chmod(0o755)

    def run_snippet(self, interactive: bool):
        flag = "-ic" if interactive else "-c"
        return subprocess.run(
            [
                str(FISH),
                "--no-config",
                flag,
                f"source {shlex.quote(str(SNIPPET))}",
            ],
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )

    def test_noninteractive_shell_skips_starship(self):
        result = self.run_snippet(interactive=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "calls").exists())

    def test_interactive_shell_initializes_starship(self):
        result = self.run_snippet(interactive=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "calls").read_text().splitlines(), ["init fish"])
