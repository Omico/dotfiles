"""End-to-end CLI tests for equip list, install, sync, update, --dry-run, and preflight."""

from __future__ import annotations

import io
import os
import re
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import patch

from equip.cli import run
from equip.runtime import Environment, UserPaths


def _completed(
    argv: Sequence[str],
    *,
    returncode: int = 0,
    stdout: str = "",
    stderr: str = "",
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=list(argv), returncode=returncode, stdout=stdout, stderr=stderr
    )


class _TtyBuffer(io.StringIO):
    def isatty(self) -> bool:
        return True


class CliWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="equip-cli-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.packages_dir = self.root / "packages"
        self.packages_dir.mkdir()
        (self.packages_dir / "ripgrep.toml").write_text(
            'name = "ripgrep"\n[linux]\napt = "ripgrep"\n',
            encoding="utf-8",
        )
        (self.packages_dir / "jq.toml").write_text(
            'name = "jq"\n[linux]\napt = "jq"\n',
            encoding="utf-8",
        )
        (self.packages_dir / "ghostty.toml").write_text(
            'name = "Ghostty"\n[linux]\nsnap = { package = "ghostty", classic = true }\n',
            encoding="utf-8",
        )
        self.manifest = self.root / "equip.toml"
        self.manifest.write_text(
            "[packages]\nripgrep = true\njq = true\nghostty = true\n",
            encoding="utf-8",
        )
        self.paths = UserPaths(
            home=self.root,
            bin_dir=self.root / ".local/bin",
            cache_dir=self.root / ".cache/equip",
            data_dir=self.root / ".local/share",
            config_dir=self.root / ".config/equip",
            applications_dir=self.root / "Applications",
        )

    def _make_fake_linux_env(
        self,
        installed: dict[str, str],
        *,
        is_interactive: bool = True,
        sudo_n_ok: bool = True,
    ):
        invoked: list[list[str]] = []

        def runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            invoked.append(cmd)
            if cmd == ["sudo", "-n", "true"]:
                return _completed(cmd, returncode=0 if sudo_n_ok else 1)
            if cmd[0] == "dpkg-query":
                lines = []
                queried = cmd[3:]
                missing = False
                for pkg in queried:
                    if pkg in installed:
                        lines.append(f"{pkg}\tinstall ok installed\t{installed[pkg]}")
                    else:
                        missing = True
                return _completed(
                    cmd,
                    returncode=1 if missing else 0,
                    stdout="\n".join(lines) + ("\n" if lines else ""),
                )
            if cmd == ["snap", "list"]:
                lines = ["Name Version Rev"]
                for pkg, ver in installed.items():
                    if pkg == "ghostty":
                        lines.append(f"{pkg} {ver} 1")
                return _completed(cmd, stdout="\n".join(lines) + "\n")
            if "apt" in cmd and "update" in cmd:
                return _completed(cmd)
            if "apt" in cmd and "install" in cmd:
                is_upgrade = "--only-upgrade" in cmd
                start = (
                    cmd.index("--only-upgrade") + 1
                    if is_upgrade
                    else cmd.index("-y") + 1
                )
                for pkg in cmd[start:]:
                    installed[pkg] = "14.1.1" if is_upgrade else "14.1.0"
                return _completed(cmd)
            if "snap" in cmd and "install" in cmd:
                pkg = cmd[cmd.index("install") + 1]
                installed[pkg] = "1.4.0"
                return _completed(cmd)
            if "snap" in cmd and "refresh" in cmd:
                pkg = cmd[cmd.index("refresh") + 1]
                installed[pkg] = "1.4.1"
                return _completed(cmd)
            return _completed(cmd, returncode=1, stderr=f"unexpected cmd: {cmd}")

        env = Environment(
            os_name="linux",
            paths=self.paths,
            runner=runner,
            is_interactive=is_interactive,
            which=lambda name: (
                f"/usr/bin/{name}"
                if name in {"apt", "dpkg-query", "snap", "sudo"}
                else None
            ),
        )
        return env, invoked

    def test_list_reports_installed_and_missing_without_exposing_backend(self) -> None:
        # `equip list` probes in batch and prints status without leaking backend names.
        env, invoked = self._make_fake_linux_env({"ripgrep": "14.1.0"})
        out, err = io.StringIO(), io.StringIO()
        code = run(
            [
                "--packages-dir",
                str(self.packages_dir),
                "--manifest",
                str(self.manifest),
                "list",
            ],
            env=env,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("ripgrep  installed  14.1.0", out.getvalue())
        self.assertIn("jq       missing", out.getvalue())
        self.assertIn("ghostty  missing", out.getvalue())
        self.assertNotIn("apt", out.getvalue())
        self.assertNotIn("snap", out.getvalue())
        # Exactly one dpkg-query batch call for both ripgrep and jq.
        dpkg_calls = [cmd for cmd in invoked if cmd[0] == "dpkg-query"]
        self.assertEqual(len(dpkg_calls), 1)

    def test_sync_dry_run_renders_plan_without_mutating(self) -> None:
        # `equip sync --dry-run` computes the plan and invokes zero install commands.
        installed = {"ripgrep": "14.1.0"}
        env, invoked = self._make_fake_linux_env(installed)
        out, err = io.StringIO(), io.StringIO()
        code = run(
            [
                "--packages-dir",
                str(self.packages_dir),
                "--manifest",
                str(self.manifest),
                "sync",
                "--dry-run",
            ],
            env=env,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("ripgrep: already installed (14.1.0)", out.getvalue())
        self.assertIn("jq: would install", out.getvalue())
        self.assertIn("ghostty: would install", out.getvalue())
        self.assertFalse(any("install" in cmd for cmd in invoked))

    def test_sync_batches_apt_install_and_never_uninstalls(self) -> None:
        # `equip sync` refreshes apt once, batches missing apt installs, and never uninstalls.
        installed = {"unmanaged-extra": "9.9.9"}
        env, invoked = self._make_fake_linux_env(installed)
        out, err = io.StringIO(), io.StringIO()
        code = run(
            [
                "--packages-dir",
                str(self.packages_dir),
                "--manifest",
                str(self.manifest),
                "sync",
            ],
            env=env,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("ripgrep: installed (14.1.0)", out.getvalue())
        self.assertIn("jq: installed (14.1.0)", out.getvalue())
        self.assertIn("ghostty: installed (1.4.0)", out.getvalue())
        self.assertIn("unmanaged-extra", installed)
        self.assertIn(
            ["sudo", "apt", "update", "-o", "APT::Update::Error-Mode=any"], invoked
        )
        self.assertIn(["sudo", "apt", "install", "-y", "ripgrep", "jq"], invoked)
        self.assertIn(["sudo", "snap", "install", "ghostty", "--classic"], invoked)

    def test_sync_non_interactive_preflight_blocks_partial_mutations(self) -> None:
        # When non-interactive sudo fails preflight, no install commands are executed at all.
        installed: dict[str, str] = {}
        env, invoked = self._make_fake_linux_env(
            installed, is_interactive=False, sudo_n_ok=False
        )
        out, err = io.StringIO(), io.StringIO()
        code = run(
            [
                "--packages-dir",
                str(self.packages_dir),
                "--manifest",
                str(self.manifest),
                "sync",
            ],
            env=env,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 1)
        self.assertIn("Non-interactive", err.getvalue())
        self.assertFalse(any("install" in cmd for cmd in invoked))

    def test_install_single_package_works_without_manifest(self) -> None:
        # `equip install ghostty` installs a named package directly from the catalog.
        installed: dict[str, str] = {}
        env, _ = self._make_fake_linux_env(installed)
        out, err = io.StringIO(), io.StringIO()
        code = run(
            ["--packages-dir", str(self.packages_dir), "install", "ghostty"],
            env=env,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 0)
        self.assertEqual(installed.get("ghostty"), "1.4.0")
        self.assertIn("ghostty: installed (1.4.0)", out.getvalue())

    def test_update_upgrades_only_installed_packages_and_skips_missing(self) -> None:
        # `equip update` upgrades already-installed items and skips missing ones without installing them.
        installed = {"ripgrep": "14.1.0"}
        env, invoked = self._make_fake_linux_env(installed)
        out, err = io.StringIO(), io.StringIO()
        code = run(
            [
                "--packages-dir",
                str(self.packages_dir),
                "--manifest",
                str(self.manifest),
                "update",
            ],
            env=env,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 0)
        self.assertEqual(installed["ripgrep"], "14.1.1")
        self.assertNotIn("ghostty", installed)
        self.assertIn("ripgrep: updated (14.1.1)", out.getvalue())
        self.assertIn("ghostty: skipped (not installed)", out.getvalue())
        self.assertIn(
            ["sudo", "apt", "install", "-y", "--only-upgrade", "ripgrep"],
            invoked,
        )

    def test_install_unknown_package_returns_non_zero_with_stderr(self) -> None:
        # Requesting an unknown package ID exits 1 with a clear stderr message.
        env, _ = self._make_fake_linux_env({})
        out, err = io.StringIO(), io.StringIO()
        code = run(
            ["--packages-dir", str(self.packages_dir), "install", "does-not-exist"],
            env=env,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 1)
        self.assertIn("does-not-exist", err.getvalue())

    def test_status_and_plan_are_colored_on_a_terminal(self) -> None:
        # Installed status is green, missing status is yellow, and dry-run installs are yellow on a TTY.
        env, _ = self._make_fake_linux_env({"ripgrep": "14.1.0"})
        out, err = _TtyBuffer(), _TtyBuffer()
        with patch.dict(os.environ, {"TERM": "xterm-256color"}):
            os.environ.pop("NO_COLOR", None)
            code = run(
                [
                    "--packages-dir",
                    str(self.packages_dir),
                    "--manifest",
                    str(self.manifest),
                    "list",
                ],
                env=env,
                stdout=out,
                stderr=err,
            )
        text = out.getvalue()
        plain = re.sub(r"\x1b\[[0-9;]*m", "", text)
        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("ripgrep  installed  14.1.0", plain)
        self.assertIn("jq       missing", plain)
        self.assertIn("\x1b[32minstalled\x1b[0m", text)
        self.assertIn("\x1b[33mmissing\x1b[0m", text)
        self.assertIn("\x1b[2m  14.1.0\x1b[0m", text)

        plan_out, plan_err = _TtyBuffer(), _TtyBuffer()
        with patch.dict(os.environ, {"TERM": "xterm-256color"}):
            os.environ.pop("NO_COLOR", None)
            plan_code = run(
                [
                    "--packages-dir",
                    str(self.packages_dir),
                    "--manifest",
                    str(self.manifest),
                    "sync",
                    "--dry-run",
                ],
                env=env,
                stdout=plan_out,
                stderr=plan_err,
            )
        plan_text = plan_out.getvalue()
        self.assertEqual(plan_code, 0)
        self.assertIn("\x1b[32malready installed\x1b[0m", plan_text)
        self.assertIn("\x1b[33mwould install\x1b[0m", plan_text)
