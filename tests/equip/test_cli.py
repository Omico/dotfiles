"""End-to-end CLI tests for equip list, install, sync, update, --dry-run, and preflight."""

from __future__ import annotations

import io
import os
import re
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from equip.cli import run
from equip.providers.registry import ProviderRegistry, default_provider_registry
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
        snaps = {"ghostty", "yq"}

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
                        prefix = f"{pkg}\t" if "${Package}" in cmd[2] else ""
                        lines.append(f"{prefix}install ok installed\t{installed[pkg]}")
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
                    if pkg in snaps:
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
                snaps.add(pkg)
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

    def _cli(
        self,
        env: Environment,
        *args: str,
        registry: ProviderRegistry | None = None,
        expected: int = 0,
    ) -> str:
        out, err = io.StringIO(), io.StringIO()
        code = run(
            ["--packages-dir", str(self.packages_dir), *args],
            env=env,
            registry=registry,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, expected, err.getvalue())
        return out.getvalue() if not expected else err.getvalue()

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

    def test_update_follows_ownership_across_manifest_changes(self) -> None:
        installed = {"jq": "14.1.0"}
        env, invoked = self._make_fake_linux_env(installed)
        self._cli(env, "install", "ripgrep", "jq")
        self._cli(env, "adopt", "jq", "--dry-run")
        for adopted in (False, True):
            if adopted:
                self.assertIn("jq: adopted", self._cli(env, "adopt", "jq"))
            for entry in ("jq", None, "ghostty"):
                flags = []
                if entry:
                    self.manifest.write_text(f"[packages]\n{entry} = true\n")
                    flags = ["--manifest", str(self.manifest)]
                for ids in ((), ("jq",), ("ripgrep",)):
                    with self.subTest(adopted=adopted, manifest=entry, ids=ids):
                        installed.update(jq="14.1.0", ripgrep="14.1.0")
                        expected = {"ripgrep", "jq"} if adopted else {"ripgrep"}
                        if ids:
                            expected.intersection_update(ids)
                        invoked.clear()
                        preview = self._cli(env, *flags, "update", *ids, "--dry-run")
                        self.assertEqual(
                            set(
                                re.findall(
                                    r"^(\w+): would update", preview, re.MULTILINE
                                )
                            ),
                            expected,
                        )
                        self.assertFalse(any("sudo" in cmd for cmd in invoked))
                        self.assertEqual(set(installed.values()), {"14.1.0"})
                        self._cli(env, *flags, "update", *ids)
                        upgrades = [cmd for cmd in invoked if "--only-upgrade" in cmd]
                        self.assertEqual(len(upgrades), int(bool(expected)))
                        if expected:
                            self.assertEqual(
                                upgrades[0][:5],
                                ["sudo", "apt", "install", "-y", "--only-upgrade"],
                            )
                            self.assertCountEqual(upgrades[0][5:], expected)
                        else:
                            self.assertFalse(any("sudo" in cmd for cmd in invoked))
                        self.assertEqual(
                            {k for k, v in installed.items() if v == "14.1.1"}, expected
                        )
                        self.assertNotIn("ghostty", installed)

    def test_adopt_requires_installed_named_packages(self) -> None:
        installed: dict[str, str] = {}
        env, invoked = self._make_fake_linux_env(installed)
        self._cli(env, "adopt", expected=2)
        self.assertIn("not installed", self._cli(env, "adopt", "jq", expected=1))
        self._cli(env, "install", "jq", "--dry-run")
        installed["jq"] = "1"
        self._cli(env, "update", "jq")
        self.assertFalse(any("sudo" in cmd for cmd in invoked))

    def test_sync_only_manages_new_installs(self) -> None:
        installed = {"jq": "1"}
        env, invoked = self._make_fake_linux_env(installed)
        self._cli(env, "--manifest", str(self.manifest), "sync")
        del installed["ghostty"]
        invoked.clear()
        result = self._cli(env, "update")
        self.assertIn("ghostty: skipped (not installed)", result)
        self.assertIn("ripgrep: updated (14.1.1)", result)
        self.assertEqual(installed, {"jq": "1", "ripgrep": "14.1.1"})
        self.assertFalse(any("refresh" in cmd for cmd in invoked))

    def test_update_when_no_new_versions_are_available(self) -> None:
        installed = {"ripgrep": "14.1.1", "jq": "14.1.1"}
        env, invoked = self._make_fake_linux_env(installed)
        for name, expected in (("ripgrep", ["ripgrep"]), ("jq", ["jq", "ripgrep"])):
            self._cli(env, "adopt", name)
            invoked.clear()
            result = self._cli(env, "update")
            self.assertEqual(result.count("up to date"), len(expected))
            self.assertEqual(
                [cmd[5:] for cmd in invoked if "--only-upgrade" in cmd], [expected]
            )

    def test_adoption_does_not_install_or_require_privileges(self) -> None:
        env, invoked = self._make_fake_linux_env(
            {"jq": "1"}, is_interactive=False, sudo_n_ok=False
        )
        preview = self._cli(env, "adopt", "jq", "--dry-run")
        self.assertIn("would adopt (apt)", preview)
        self.assertFalse(self.paths.data_dir.exists())
        self._cli(env, "adopt", "jq")
        self.assertTrue(all(cmd[0] == "dpkg-query" for cmd in invoked))

    def test_bulk_update_ignores_unmanaged_packages_without_probing(self) -> None:
        env, invoked = self._make_fake_linux_env({"jq": "1"})
        self.assertIn("equip adopt", self._cli(env, "update"))
        self.assertEqual(invoked, [])

    def test_adopt_refuses_ambiguous_installations(self) -> None:
        (self.packages_dir / "demo.toml").write_text(
            'name = "Demo"\n[linux]\napt = "demo"\nsnap = "ghostty"\nrecommended = "apt"\n'
        )
        env, _ = self._make_fake_linux_env({"demo": "1", "ghostty": "2"})
        error = self._cli(env, "adopt", "demo", expected=1)
        self.assertIn("Multiple installations", error)
        self.assertIn("not managed", self._cli(env, "update", "demo"))

    def test_failed_install_does_not_grant_update_permission(self) -> None:
        installed: dict[str, str] = {}
        env, _ = self._make_fake_linux_env(
            installed, is_interactive=False, sudo_n_ok=False
        )
        self._cli(env, "install", "jq", expected=1)
        installed["jq"] = "1"
        self.assertIn("not managed", self._cli(env, "update", "jq"))

    def test_sync_does_not_adopt_after_failed_probe(self) -> None:
        installed = {"jq": "1"}
        env, commands = self._make_fake_linux_env(installed)
        self.manifest.write_text("[packages]\njq = true\n")

        def runner(argv: Sequence[str]):
            if argv[0] == "dpkg-query" and not commands:
                commands.append(list(argv))
                return _completed(argv, returncode=2, stderr="query failed")
            if "install" in argv:
                commands.append(list(argv))
                return _completed(argv, stdout="jq is already the newest version")
            return env.runner(argv)

        error = self._cli(
            replace(env, runner=runner),
            "--manifest",
            str(self.manifest),
            "sync",
            expected=1,
        )
        self.assertIn("query failed", error)
        self.assertFalse(any("sudo" in cmd for cmd in commands))
        self.assertIn("not managed", self._cli(env, "update", "jq"))
        self.assertEqual(installed, {"jq": "1"})

    def test_successful_command_without_installation_does_not_grant_ownership(
        self,
    ) -> None:
        installed: dict[str, str] = {}
        env, _ = self._make_fake_linux_env(installed)

        def runner(argv: Sequence[str]):
            return _completed(argv) if "install" in argv else env.runner(argv)

        self._cli(replace(env, runner=runner), "install", "jq", expected=1)
        installed["jq"] = "external"
        self.assertIn("not managed", self._cli(env, "update", "jq"))

    def test_partial_snap_install_preserves_successes(self) -> None:
        (self.packages_dir / "yq.toml").write_text(
            'name = "yq"\n[linux]\nsnap = "yq"\n'
        )
        installed: dict[str, str] = {}
        env, _ = self._make_fake_linux_env(installed)

        def runner(argv: Sequence[str]):
            if list(argv)[-3:] == ["snap", "install", "yq"]:
                return _completed(argv, returncode=1, stderr="unavailable")
            return env.runner(argv)

        error = self._cli(
            replace(env, runner=runner), "install", "ghostty", "yq", expected=1
        )
        self.assertNotIn("ghostty", error)
        self.assertIn("yq", error)
        self.assertIn("already installed", self._cli(env, "install", "ghostty"))
        self.assertIn("updated", self._cli(env, "update", "ghostty"))
        self.assertEqual(installed, {"ghostty": "1.4.1"})

    def test_partial_apt_batch_records_only_confirmed_installations(self) -> None:
        installed: dict[str, str] = {}
        env, _ = self._make_fake_linux_env(installed)

        def runner(argv: Sequence[str]):
            if "install" in argv:
                installed["jq"] = "1"
                return _completed(argv, returncode=1, stderr="incomplete transaction")
            return env.runner(argv)

        error = self._cli(
            replace(env, runner=runner), "install", "jq", "ripgrep", expected=1
        )
        self.assertIn("ripgrep", error)
        self.assertNotIn("jq", error)
        installed["ripgrep"] = "external"
        self._cli(env, "update")
        self.assertEqual(installed, {"jq": "14.1.1", "ripgrep": "external"})

    def test_receipt_error_reports_each_adoption(self) -> None:
        installed = {"jq": "1", "ripgrep": "2"}
        env, _ = self._make_fake_linux_env(installed)
        (self.paths.data_dir / "equip/managed/linux/pkg-ripgrep.json").mkdir(
            parents=True
        )
        out, err = io.StringIO(), io.StringIO()
        code = run(
            ["--packages-dir", str(self.packages_dir), "adopt", "jq", "ripgrep"],
            env=env,
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 1)
        self.assertIn("jq: adopted", out.getvalue())
        self.assertIn("ripgrep", err.getvalue())
        self.assertIn("would update", self._cli(env, "update", "jq", "--dry-run"))
        self.assertIn("ripgrep", self._cli(env, "update", expected=1))
        self.assertEqual(installed, {"jq": "14.1.1", "ripgrep": "2"})

    def test_one_dpkg_installation_is_not_two_copies(self) -> None:
        (self.packages_dir / "jq.toml").write_text(
            'name = "jq"\n[linux]\nrecommended = "apt"\napt = "jq"\n'
            '[linux.deb]\npackage = "jq"\nurl = "https://example.org/jq.deb"\n'
        )
        self.manifest.write_text("[packages]\njq = true\n")
        env, _ = self._make_fake_linux_env({})
        self.assertIn("installed", self._cli(env, "install", "jq"))
        self.assertIn(
            "already installed",
            self._cli(env, "--manifest", str(self.manifest), "sync"),
        )
        self.assertIn("adopted (apt)", self._cli(env, "adopt", "jq"))
        self.assertIn("updated", self._cli(env, "update", "jq"))

    def test_adopt_keeps_the_recorded_archive_for_a_shared_dpkg_entry(self) -> None:
        definition = self.packages_dir / "jq.toml"
        archive = '[linux.deb]\npackage = "jq"\nurl = "https://example.org/jq.deb"\n'
        definition.write_text('name = "jq"\n' + archive)
        env, _ = self._make_fake_linux_env({"jq": "1"})
        self.assertIn("adopted (deb)", self._cli(env, "adopt", "jq"))
        definition.write_text(
            'name = "jq"\n[linux]\napt = "jq"\nrecommended = "apt"\n' + archive
        )
        self.assertIn("adopted (deb)", self._cli(env, "adopt", "jq"))

    def test_update_does_not_transfer_ownership_to_a_new_target(self) -> None:
        installed = {"jq": "1", "ripgrep": "2", "ghostty": "3"}
        env, invoked = self._make_fake_linux_env(installed)
        self._cli(env, "adopt", "jq")
        for backend in ('apt = "ripgrep"', 'snap = "ghostty"'):
            (self.packages_dir / "jq.toml").write_text(
                f'name = "jq"\n[linux]\n{backend}\n'
            )
            self._cli(env, "update", "jq")
        self.assertFalse(any("sudo" in cmd for cmd in invoked))

    def test_fresh_install_uses_catalog_recommendation_in_both_orders(self) -> None:
        providers = default_provider_registry()
        for name in ("apt", "snap"):
            (self.packages_dir / "demo.toml").write_text(
                f'name = "Demo"\n[linux]\nrecommended = "{name}"\napt = "demo"\nsnap = "demo"\n'
            )
            for order in (("apt", "snap"), ("snap", "apt")):
                with self.subTest(recommended=name, order=order):
                    registry = ProviderRegistry([providers.get(p) for p in order])
                    env, invoked = self._make_fake_linux_env({})
                    plan = self._cli(
                        env, "install", "demo", "--dry-run", registry=registry
                    )
                    self.assertIn(f"would install ({name})", plan)
                    self._cli(env, "install", "demo", registry=registry)
                    self.assertEqual(
                        [cmd[1] for cmd in invoked if "install" in cmd], [name]
                    )

    def test_recommendation_changes_do_not_switch_existing_installations(self) -> None:
        package = self.packages_dir / "demo.toml"
        definition = 'name = "Demo"\n[linux]\napt = "demo"\nsnap = "ghostty"\n'
        package.write_text(definition + 'recommended = "apt"\n')
        installed: dict[str, str] = {}
        env, invoked = self._make_fake_linux_env(installed)
        self._cli(env, "install", "demo")
        package.write_text(definition + 'recommended = "snap"\n')
        self.assertIn("already installed", self._cli(env, "install", "demo"))
        installed["ghostty"] = "1.4.0"
        invoked.clear()
        self._cli(env, "update")
        self.assertEqual(installed, {"demo": "14.1.1", "ghostty": "1.4.0"})
        self.assertFalse(any("snap" in cmd for cmd in invoked))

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
