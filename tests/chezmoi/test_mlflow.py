"""Lock MLflow LaunchAgent port checks, plist rendering, and reload skips."""

import os
import shlex
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from typing_extensions import override

ROOT = Path(__file__).resolve().parents[2]
FUNCTION = (
    ROOT / "home/dot_config/fish/exact_functions/exact_darwin/mlflow-launchd.fish"
)
FISH = shutil.which("fish")


@unittest.skipUnless(FISH, "fish is required")
class MLflowLaunchdTests(unittest.TestCase):
    def __init__(self, methodName: str = "runTest") -> None:
        super().__init__(methodName)
        self.temporary: tempfile.TemporaryDirectory[str]
        self.root: Path
        self.binaries: Path
        self.env: dict[str, str]

    @override
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="mlflow-launchd-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.binaries = self.root / "bin"
        self.binaries.mkdir()
        for name in ("dirname", "id", "mkdir", "plutil"):
            binary = shutil.which(name)
            if binary is None:
                self.skipTest(f"{name} is required")
            (self.binaries / name).symlink_to(binary)
        self.executable(
            "launchctl",
            '#!/bin/sh\nprintf \'launchctl %s\\n\' "$*" >> "$HOME/calls"\nexit 0\n',
        )
        self.executable("mlflow", "#!/bin/sh\nexit 0\n")
        self.env = {
            **os.environ,
            "HOME": str(self.root),
            "PATH": str(self.binaries),
        }

    def executable(self, name: str, body: str):
        path = self.binaries / name
        _ = path.write_text(body)
        path.chmod(0o755)

    def run_mlflow(self, command: str):
        result = subprocess.run(
            [
                str(FISH),
                "--no-config",
                "-c",
                (
                    "set -g fish_platform darwin\n"
                    + f"source {shlex.quote(str(FUNCTION))}\n{command}"
                ),
            ],
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
        )
        calls = self.root / "calls"
        recorded = calls.read_text().splitlines() if calls.exists() else []
        return result, recorded

    def test_non_numeric_and_out_of_range_ports_fail_before_launchd(self):
        for port in ("no", "0", "65536"):
            with self.subTest(port=port):
                (self.root / "calls").unlink(missing_ok=True)
                self.env["MLFLOW_PORT"] = port
                result, calls = self.run_mlflow("mlflow-launchd install")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("MLFLOW_PORT", result.stderr)
                self.assertEqual(calls, [])
        _ = self.env.pop("MLFLOW_PORT")

    def test_plist_escapes_the_data_directory(self):
        self.env["MLFLOW_DATA_DIR"] = str(self.root / "data&dir")
        result, calls = self.run_mlflow("mlflow-launchd plist")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [])
        self.assertIn("io.local.mlflow", result.stdout)
        self.assertIn("data&amp;dir", result.stdout)
        self.assertNotIn("data&dir", result.stdout)
        self.assertIn(f"sqlite:///{self.root}/data&amp;dir/mlflow.db", result.stdout)
        self.assertIn(f"file://{self.root}/data&amp;dir/artifacts", result.stdout)

    def test_unchanged_plist_starts_without_reloading(self):
        self.env["MLFLOW_PORT"] = "5000"
        rendered, _ = self.run_mlflow("mlflow-launchd plist")
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        plist = self.root / "Library/LaunchAgents/io.local.mlflow.plist"
        plist.parent.mkdir(parents=True)
        _ = plist.write_text(rendered.stdout)
        (self.root / "calls").unlink(missing_ok=True)
        result, calls = self.run_mlflow("mlflow-launchd start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Started io.local.mlflow at http://127.0.0.1:5000", result.stdout)
        self.assertTrue(any(line.startswith("launchctl kickstart") for line in calls))
        self.assertFalse(
            any("bootout" in line or "bootstrap" in line for line in calls)
        )

    def test_changed_port_reloads_the_loaded_agent(self):
        self.env["MLFLOW_PORT"] = "5000"
        rendered, _ = self.run_mlflow("mlflow-launchd plist")
        self.assertEqual(rendered.returncode, 0, rendered.stderr)
        plist = self.root / "Library/LaunchAgents/io.local.mlflow.plist"
        plist.parent.mkdir(parents=True)
        _ = plist.write_text(rendered.stdout)
        (self.root / "calls").unlink(missing_ok=True)
        self.env["MLFLOW_PORT"] = "5001"
        result, calls = self.run_mlflow("mlflow-launchd start")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any("bootout" in line for line in calls))
        self.assertTrue(any(line.startswith("launchctl bootstrap") for line in calls))
        self.assertLess(
            next(index for index, line in enumerate(calls) if "bootout" in line),
            next(index for index, line in enumerate(calls) if "bootstrap" in line),
        )
