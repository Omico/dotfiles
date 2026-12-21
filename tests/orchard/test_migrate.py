"""Exercise migration exit states without changing installed applications."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FISH = shutil.which("fish")


@unittest.skipUnless(FISH, "fish is required")
class MigrationTests(unittest.TestCase):
    def run_migration(
        self,
        *,
        query: int = 0,
        uninstall: int = 0,
        install: int = 0,
        prepare: int = 0,
        restore: int = 0,
        callback: int = 0,
        plan: bool = False,
    ):
        with tempfile.TemporaryDirectory(prefix="orchard-migrate-") as directory:
            root = Path(directory)
            apps = root / "config/orchard/apps"
            apps.mkdir(parents=True)
            for app in ("failed", "successful"):
                _ = (apps / f"{app}.fish").write_text(
                    f"""set -g orchard_app_id {app}
set -g orchard_app_display_name {app}
set -g orchard_app_download_type pkg
set -g orchard_app_download_url https://example.invalid/{app}
set -g orchard_app_bundle_path "$HOME/{app}.app"
function orchard_after_install_callback
    test {app} != failed; or return $callback_status
end
"""
                )
            binaries = root / "bin"
            binaries.mkdir()
            for name, body in {
                "brew": """case "$1" in
outdated)
    [ "$query_status" -eq 0 ] || { echo 'query failed' >&2; exit "$query_status"; }
    printf 'failed\\nsuccessful\\nmissing\\n';;
uninstall)
    echo "uninstall $3" >> "$HOME/calls"
    [ "$3" != failed ] || exit "$uninstall_status";;
install)
    echo "restore $3" >> "$HOME/calls"
    exit "$restore_status";;
esac
""",
                "aria2c": "exit 0",
                "pkgutil": """case "$2" in
    */failed-*) exit "$prepare_status";;
esac
""",
                "sudo": """case "$3" in
    */failed-*) echo 'install failed' >> "$HOME/calls"; exit "$install_status";;
    */successful-*) echo 'install successful' >> "$HOME/calls";;
    *) exit 99;;
esac
""",
            }.items():
                target = binaries / name
                _ = target.write_text("#!/bin/sh\n" + body)
                target.chmod(0o755)
            result = subprocess.run(
                [
                    str(FISH),
                    "--no-config",
                    str(ROOT / "home/dot_local/bin/executable_orchard"),
                    "migrate",
                    "brew",
                    *(["--plan"] if plan else []),
                ],
                env={
                    **os.environ,
                    "HOME": directory,
                    "XDG_CONFIG_HOME": str(root / "config"),
                    "PATH": str(binaries) + os.pathsep + os.environ["PATH"],
                    "XDG_CACHE_HOME": str(root / "cache"),
                    "XDG_STATE_HOME": str(root / "state"),
                    "prepare_status": str(prepare),
                    "restore_status": str(restore),
                    "callback_status": str(callback),
                    "query_status": str(query),
                    "uninstall_status": str(uninstall),
                    "install_status": str(install),
                },
                capture_output=True,
                text=True,
                check=False,
            )
            calls = root / "calls"
            return result, calls.read_text() if calls.exists() else ""

    def test_query_failure_is_not_an_empty_plan(self):
        result, calls = self.run_migration(query=8)
        self.assertEqual(result.returncode, 8)
        self.assertIn("query failed", result.stderr)
        self.assertNotIn("No outdated", result.stdout)
        self.assertEqual(calls, "")

    def test_partial_failures_survive_later_success_and_missing_report(self):
        for failed_stage in ("uninstall", "install"):
            with self.subTest(stage=failed_stage):
                result, calls = self.run_migration(
                    uninstall=9 if failed_stage == "uninstall" else 0,
                    install=9 if failed_stage == "install" else 0,
                )
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("install successful", calls)
                self.assertIn("missing", result.stdout)
                if failed_stage == "uninstall":
                    self.assertNotIn("install failed", calls.splitlines())

    def test_preparation_failure_keeps_cask(self):
        result, calls = self.run_migration(prepare=1)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            calls.splitlines(), ["uninstall successful", "install successful"]
        )

    def test_restore_only_after_install_failure(self):
        for restore in (0, 1):
            result, calls = self.run_migration(install=9, restore=restore)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(
                calls.splitlines(),
                [
                    "uninstall failed",
                    "install failed",
                    "restore failed",
                    "uninstall successful",
                    "install successful",
                ],
            )
            self.assertEqual("Restore failed" in result.stderr, bool(restore))
        result, calls = self.run_migration(callback=9)
        self.assertEqual(result.returncode, 1)
        self.assertIn("orchard install failed", result.stderr)
        self.assertNotIn("restore", calls)

    def test_success_and_plan_return_zero(self):
        result, calls = self.run_migration()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install failed", calls)
        result, calls = self.run_migration(plan=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, "")


if __name__ == "__main__":
    _ = unittest.main()
