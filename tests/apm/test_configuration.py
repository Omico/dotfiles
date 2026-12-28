"""Exercise APM environment selection and merges without a terminal or account."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import cast

from typing_extensions import override

from tests.apm.support import render_apm

FISH = shutil.which("fish")


@unittest.skipUnless(FISH and shutil.which("yq"), "fish and yq are required")
class ConfigurationTests(unittest.TestCase):
    def __init__(self, methodName: str = "runTest") -> None:
        super().__init__(methodName)
        self.root: Path
        self.sources: Path
        self.runtime: Path
        self.rendered: Path
        self.env: dict[str, str]

    @override
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="apm-configuration-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.sources = self.root / "dot_apm"
        self.sources.mkdir()
        for name, package in {
            "base": "shared/package",
            "external": "external/package",
            "internal": "internal/package",
            "custom": "local/custom",
        }.items():
            _ = (self.sources / f"apm.{name}.yml").write_text(
                f"dependencies:\n  apm: [{package}]\n"
            )
        self.runtime = self.root / "runtime/apm.yml"
        self.rendered = render_apm(self.root)
        binaries = self.root / "bin"
        binaries.mkdir()
        gh = binaries / "gh"
        _ = gh.write_text('#!/bin/sh\necho called >> "$HOME/gh-calls"\nexit 1\n')
        gh.chmod(0o755)
        self.env = {
            **os.environ,
            "HOME": str(self.root),
            "TMPDIR": str(self.root),
            "PATH": str(binaries) + os.pathsep + os.environ["PATH"],
        }

    def merge(self):
        return subprocess.run(
            [
                str(FISH),
                "--no-config",
                "-c",
                """source "$argv[1]"
set -g __apm_home "$HOME/runtime"
function chezmoi
    echo "$HOME"
end
__apm-merge-source-config
""",
                str(self.rendered),
            ],
            env=self.env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )

    def packages(self, path: Path):
        result = subprocess.run(
            ["yq", "-o=json", ".dependencies.apm", str(path)],
            capture_output=True,
            text=True,
            check=True,
        )
        return cast(list[str], json.loads(result.stdout))

    def test_merge_needs_no_account_or_local_selector(self):
        result = self.merge()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.sources / "apm.environment").exists())
        self.assertFalse((self.root / "gh-calls").exists())

    def test_switch_ignores_leftover_selector_and_preserves_local_dependencies(self):
        leftover = self.sources / "apm.environment"
        _ = leftover.write_text("internal\n")
        result = self.merge()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.packages(self.runtime),
            ["external/package", "local/custom", "shared/package"],
        )
        self.assertEqual(leftover.read_text(), "internal\n")

        self.rendered = render_apm(self.root, "internal")
        result = self.merge()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.packages(self.runtime),
            ["internal/package", "local/custom", "shared/package"],
        )
        previous = self.runtime.read_bytes()
        result = self.merge()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.runtime.read_bytes(), previous)
        self.assertEqual(
            self.packages(self.sources / "apm.custom.yml"), ["local/custom"]
        )
        self.assertFalse((self.root / "gh-calls").exists())
