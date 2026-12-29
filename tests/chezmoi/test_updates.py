"""Verify rendered update scripts propagate failures to chezmoi."""

import json
import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from xml.sax.saxutils import escape

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.chezmoi.support import render_script

ROOT = Path(__file__).resolve().parents[2]
FISH = shutil.which("fish")
CHEZMOI = shutil.which("chezmoi")


@unittest.skipUnless(FISH and CHEZMOI, "fish and chezmoi are required")
class UpdateTests(unittest.TestCase):
    def run_update(
        self,
        name: str,
        failed_command: str = "",
        missing: tuple[str, ...] = (),
        *,
        bootstrap_rust: bool = False,
        platform: str = "darwin",
    ):
        with tempfile.TemporaryDirectory(prefix="chezmoi-update-") as directory:
            root = Path(directory)
            binaries = root / "bin"
            binaries.mkdir()
            for command in (
                "brew",
                "mas",
                "pi",
                "pnpm",
                "fnm",
                "rustup",
                "rustc",
                "sccache",
                "snap",
                "sudo",
                "uv",
            ):
                if command in missing and command != "pi":
                    continue
                binary = binaries / command
                if command == "pi":
                    binary = root / ".local/bin/pi"
                    binary.parent.mkdir(parents=True)
                if bootstrap_rust and command == "rustc":
                    binary = root / "rustc-stub"
                _ = binary.write_text(
                    "#!/bin/sh\n"
                    + f'echo "{command} $*" >> "$HOME/calls"\n'
                    + f'[ "{command} $*" != "$failed_command" ] || exit 7\n'
                    + (
                        '/bin/mkdir -p "$HOME/.cargo/bin"\n'
                        + '/bin/cp "$HOME/rustc-stub" "$HOME/.cargo/bin/rustc"\n'
                        if bootstrap_rust and command == "rustup"
                        else ""
                    )
                    + ('echo "rustc 1.0.0"\n' if command == "rustc" else "")
                    + "exit 0\n"
                )
                binary.chmod(0o755)
            source = ROOT / "home" / name
            script = source.read_text()
            if source.suffix == ".tmpl":
                config = root / "chezmoi.toml"
                _ = config.write_text("")
                script = render_script(
                    source,
                    config,
                    {"chezmoi": {"os": platform, "osRelease": {"id": "ubuntu"}}},
                )
            prelude = ""
            if name == "run_after_90-update-pi.fish":
                if "pi" not in missing:
                    other_pi = binaries / "pi"
                    other_pi.write_text("#!/bin/sh\nexit 9\n")
                    other_pi.chmod(0o755)
                fish = ROOT / "home/dot_config/fish"
                prelude = (
                    f"source {shlex.quote(str(fish / 'exact_conf.d/00-core-functions.fish'))}\n"
                    + f"source {shlex.quote(str(fish / 'exact_functions/pi.fish'))}\n"
                )
            if "homebrew" in name:
                prelude = (
                    "source "
                    + shlex.quote(
                        str(
                            ROOT
                            / "home/dot_config/fish/exact_functions/exact_darwin/brew.fish"
                        )
                    )
                    + "\n"
                )
            if "pnpm" in name:
                fish = ROOT / "home/dot_config/fish"
                prelude = (
                    'set -gx PNPM_HOME "$HOME"\n'
                    + f"source {shlex.quote(str(fish / 'exact_conf.d/00-core-functions.fish'))}\n"
                    + f"source {shlex.quote(str(fish / 'exact_functions/pnpm.fish'))}\n"
                )
            if "node" in name:
                prelude = "function fnm-upgrade-latest-lts; fnm upgrade; end\n"
            result = subprocess.run(
                [str(FISH), "--no-config", "-c", prelude + script],
                env={
                    **os.environ,
                    "HOME": directory,
                    "PATH": str(binaries),
                    "failed_command": failed_command,
                },
                capture_output=True,
                text=True,
                check=False,
            )
            calls = root / "calls"
            return result, calls.read_text().splitlines() if calls.exists() else []

    def test_matching_7zip_tag_requires_a_working_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "chezmoi.toml"
            _ = config.write_text("")
            stamp = root / ".cache/7zip-zstd/tag"
            stamp.parent.mkdir(parents=True)
            _ = stamp.write_text("v1\n")
            binary = root / ".local/bin/7z"
            binary.parent.mkdir(parents=True)
            script = render_script(
                ROOT / "home/run_after_90-update-7zip-zstd.fish.tmpl",
                config,
                {"chezmoi": {"os": "linux", "arch": "amd64", "workingTree": directory}},
            )
            prelude = """function git
    if test "$argv[1]" = ls-remote
        echo 'hash refs/tags/v1'
    else if test "$argv[1]" = clone; and test "$argv[3]" = "$HOME/Git/mcmilk/7-Zip-zstd"
        return 7
    else
        return 1
    end
end
"""
            for status in (None, 1, 0):
                with self.subTest(status=status):
                    if status is not None:
                        _ = binary.write_text(
                            f'#!/bin/sh\n[ "$1" = i ] || exit 2\nexit {status}\n'
                        )
                        binary.chmod(0o755)
                    result = subprocess.run(
                        [str(FISH), "--no-config", "-c", prelude + script],
                        env={**os.environ, "HOME": directory},
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(
                        result.returncode, 0 if status == 0 else 7, result.stderr
                    )

    def test_apply_and_update_script_groups(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            _ = shutil.copy2(ROOT / "home/.chezmoiignore.tmpl", source)
            _ = shutil.copytree(
                ROOT / "home/.chezmoitemplates", source / ".chezmoitemplates"
            )
            for script in (ROOT / "home").glob("run_after_*"):
                purpose = script.name.split("-", 2)[2].split(".")[0]
                _ = (source / script.name).write_text(f"#!/bin/sh\necho {purpose}\n")
            config = root / "chezmoi.toml"
            _ = config.write_text(
                '[data]\nenvironment = "external"\n[update]\ncommand = "true"\n'
            )

            def run(operation: str):
                return subprocess.check_output(
                    [str(CHEZMOI), "-S", source, "-D", root, "-c", config, operation],
                    env={**os.environ, "HOME": directory},
                    text=True,
                ).splitlines()

            apply = run("apply")
            update = run("update")
            self.assertEqual(
                set(apply),
                {
                    "darwin-environment",
                    "linux-environment",
                    "codex-settings",
                    "vscode-settings",
                    "zed-settings",
                    "sccache",
                },
            )
            self.assertEqual(
                set(update),
                set(apply)
                | {
                    "7zip-zstd",
                    "homebrew",
                    "node",
                    "pi",
                    "pnpm",
                    "python",
                    "rust",
                    "ubuntu-apt",
                    "ubuntu-snap",
                },
            )
            self.assertLess(update.index("rust"), update.index("sccache"))

    def test_pnpm_self_update_skips_missing_and_propagates_failure(self):
        script = "run_after_90-update-pnpm.fish"
        result, calls = self.run_update(script, missing=("pnpm",))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [])
        result, calls = self.run_update(script, "pnpm --dir / self-update")
        self.assertEqual(calls, ["pnpm --dir / self-update"])
        self.assertEqual(result.returncode, 7, result.stderr)

    def test_python_setup_stops_at_each_failed_step(self):
        steps = [
            "uv python install 3.11",
            "uv python install 3.13 --default --preview-features python-install-default",
            "uv tool install --python 3.11 thefuck",
            "uv tool install --python 3.13 --managed-python yubikey-manager",
        ]
        for index, step in enumerate(steps):
            with self.subTest(step=step):
                result, calls = self.run_update(
                    "run_onchange_after_30-python.fish.tmpl", step
                )
                self.assertEqual(result.returncode, 7, result.stderr)
                self.assertEqual(calls, steps[: index + 1])
        result, calls = self.run_update("run_onchange_after_30-python.fish.tmpl")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, steps)

    def test_yubikey_manager_setup_is_macos_only(self):
        for platform in ("linux", "windows"):
            with self.subTest(platform=platform):
                result, calls = self.run_update(
                    "run_onchange_after_30-python.fish.tmpl", platform=platform
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(any("yubikey-manager" in call for call in calls))
                self.assertEqual(bool(calls), platform == "linux")

    def test_python_maintenance_stops_at_each_failed_step(self):
        steps = [
            "uv self update",
            "uv python upgrade",
            "uv tool upgrade --all",
        ]
        for index, step in enumerate(steps):
            with self.subTest(step=step):
                result, calls = self.run_update(
                    "run_after_90-update-python.fish.tmpl", step
                )
                self.assertEqual(result.returncode, 7, result.stderr)
                self.assertEqual(calls, steps[: index + 1])
        result, calls = self.run_update("run_after_90-update-python.fish.tmpl")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, steps)

    def test_python_maintenance_platform_scope(self):
        for platform in ("linux", "windows"):
            with self.subTest(platform=platform):
                result, calls = self.run_update(
                    "run_after_90-update-python.fish.tmpl", platform=platform
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(bool(calls), platform == "linux")

    def test_homebrew_stops_at_each_failed_step(self):
        steps = [
            "brew update",
            "brew upgrade",
            "brew cleanup",
            "brew autoremove",
            "mas upgrade",
        ]
        for index, step in enumerate(steps):
            with self.subTest(step=step):
                result, calls = self.run_update(
                    "run_after_90-update-homebrew.fish.tmpl", step
                )
                self.assertEqual(result.returncode, 7, result.stderr)
                self.assertEqual(calls, steps[: index + 1])
        result, calls = self.run_update(
            "run_after_90-update-homebrew.fish.tmpl", missing=("mas",)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, steps[:-1])

    def test_rust_stops_on_install_update_and_version_failure(self):
        steps = [
            "rustup toolchain install stable",
            "rustup update",
            "rustc --version",
            "sccache --version",
        ]
        for index, step in enumerate(steps):
            with self.subTest(step=step):
                result, calls = self.run_update(
                    "run_after_90-update-rust.fish.tmpl", step
                )
                self.assertEqual(result.returncode, 7, result.stderr)
                self.assertEqual(calls, steps[: index + 1])
        result, _ = self.run_update(
            "run_after_90-update-rust.fish.tmpl", missing=("rustc",)
        )
        self.assertEqual(result.returncode, 1, result.stderr)

    def test_pi_requires_path_lookup_then_updates_through_wrapper(self):
        script = "run_after_90-update-pi.fish"
        result, calls = self.run_update(script, missing=("pi",))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, [])
        result, calls = self.run_update(script, "pi update --all")
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertEqual(calls, ["pi update --all"])

    def test_node_and_snap_propagate_failure_and_skip_absent_tools(self):
        for name, step, tool in (
            ("run_after_90-update-node.fish", "fnm upgrade", "fnm"),
            ("run_after_90-update-ubuntu-snap.fish.tmpl", "sudo snap refresh", "snap"),
        ):
            with self.subTest(script=name):
                result, _ = self.run_update(name, step)
                self.assertEqual(result.returncode, 7, result.stderr)
                result, calls = self.run_update(name, missing=(tool,))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(calls, [])

    def test_rust_bootstrap_activates_cargo_path_in_the_same_process(self):
        result, calls = self.run_update(
            "run_after_90-update-rust.fish.tmpl", bootstrap_rust=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            calls,
            [
                "rustup toolchain install stable",
                "rustup update",
                "rustc --version",
                "sccache --version",
            ],
        )

    def test_all_scripts_return_zero_on_success(self):
        for name in (
            "run_after_90-update-homebrew.fish.tmpl",
            "run_after_90-update-rust.fish.tmpl",
            "run_after_90-update-node.fish",
            "run_after_90-update-ubuntu-snap.fish.tmpl",
        ):
            with self.subTest(script=name):
                result, _ = self.run_update(name)
                self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(FISH, "fish is required")
class NodeUpgradeTests(unittest.TestCase):
    def run_node(self, failed_command: str = ""):
        with tempfile.TemporaryDirectory(prefix="node-upgrade-") as directory:
            root = Path(directory)
            binaries = root / "bin"
            binaries.mkdir()
            bodies = {
                "fnm": """case "$1" in
list) printf '* v24.0.0 default\\n* v22.0.0\\n';;
list-remote) echo v24.0.0;;
esac
""",
                "npm": "",
            }
            for name, body in bodies.items():
                binary = binaries / name
                _ = binary.write_text(
                    f'#!/bin/sh\necho "{name} $*" >> "$HOME/calls"\n'
                    + f'[ "{name} $*" != "$failed_command" ] || exit 7\n'
                    + body
                    + "exit 0\n"
                )
                binary.chmod(0o755)
            script = "\n".join(
                "source " + shlex.quote(str(ROOT / path))
                for path in (
                    "home/dot_config/fish/exact_functions/fnm-upgrade-latest-lts.fish",
                    "home/run_after_90-update-node.fish",
                )
            )
            result = subprocess.run(
                [str(FISH), "--no-config", "-c", script],
                env={
                    **os.environ,
                    "HOME": directory,
                    "PATH": str(binaries) + ":/usr/bin:/bin",
                    "failed_command": failed_command,
                },
                capture_output=True,
                text=True,
                check=False,
            )
            return result, (root / "calls").read_text().splitlines()

    def test_failures_stop_the_real_node_update(self):
        for command in (
            "fnm use v24.0.0",
            "fnm default v24.0.0",
            "fnm uninstall v22.0.0",
            "npm install -g npm@latest",
        ):
            with self.subTest(command=command):
                result, calls = self.run_node(command)
                self.assertEqual(result.returncode, 7, result.stderr)
                self.assertEqual(calls[-1], command)

    def test_node_update_finishes_with_npm(self):
        result, calls = self.run_node()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls[-1], "npm install -g npm@latest")


@unittest.skipUnless(FISH and CHEZMOI, "fish and chezmoi are required")
class SccacheAgentTests(unittest.TestCase):
    def run_agent(
        self,
        *,
        loaded: bool = False,
        loaded_path: str = "/opt/homebrew/bin:/usr/bin:/bin",
        plist_path: str = "/opt/homebrew/bin:/usr/bin:/bin",
        domain_status: int = 0,
        bootout_status: int = 0,
        bootstrap_status: int = 0,
        service_text: str | None = None,
    ):
        with tempfile.TemporaryDirectory(prefix="sccache-agent-") as directory:
            root = Path(directory)
            binaries = root / "bin"
            binaries.mkdir()
            for name in ("id", "mkdir", "plutil"):
                binary = shutil.which(name)
                if binary is None:
                    self.skipTest(f"{name} is required")
                (binaries / name).symlink_to(binary)
            _ = (binaries / "sccache").write_text(
                '#!/bin/sh\nprintf \'sccache %s\\n\' "$*" >> "$HOME/calls"\nexit 0\n'
            )
            (binaries / "sccache").chmod(0o755)
            _ = (binaries / "launchctl").write_text(
                "#!/bin/sh\n"
                + 'printf \'launchctl %s\\n\' "$*" >> "$HOME/calls"\n'
                + 'case "$1" in\n'
                + "print)\n"
                + '  case "$2" in\n'
                + "  */me.omico.sccache)\n"
                + '    [ "${LOADED:-0}" = 1 ] || exit 1\n'
                + '    /bin/cat "$HOME/launchctl-service.txt"\n'
                + "    exit 0\n"
                + "    ;;\n"
                + "  *)\n"
                + '    exit "${DOMAIN_STATUS:-0}"\n'
                + "    ;;\n"
                + "  esac\n"
                + "  ;;\n"
                + "bootout)\n"
                + '  exit "${BOOTOUT_STATUS:-0}"\n'
                + "  ;;\n"
                + "bootstrap)\n"
                + '  exit "${BOOTSTRAP_STATUS:-0}"\n'
                + "  ;;\n"
                + "esac\n"
                + "exit 0\n"
            )
            (binaries / "launchctl").chmod(0o755)
            plist = root / "Library/LaunchAgents/me.omico.sccache.plist"
            plist.parent.mkdir(parents=True)
            stderr_path = root / "Library/Logs/sccache.log"
            _ = plist.write_text(
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                + '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                + '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
                + '<plist version="1.0"><dict>\n'
                + "<key>Label</key><string>me.omico.sccache</string>\n"
                + "<key>ProgramArguments</key><array>\n"
                + "<string>/usr/bin/env</string><string>sccache</string>\n"
                + "</array>\n"
                + "<key>EnvironmentVariables</key><dict>\n"
                + f"<key>PATH</key><string>{escape(plist_path)}</string>\n"
                + "<key>SCCACHE_START_SERVER</key><string>1</string>\n"
                + "<key>SCCACHE_NO_DAEMON</key><string>1</string>\n"
                + "<key>SCCACHE_IDLE_TIMEOUT</key><string>0</string>\n"
                + "</dict>\n"
                + "<key>StandardErrorPath</key>"
                + f"<string>{stderr_path}</string>\n"
                + "</dict></plist>\n"
            )
            if service_text is None:
                service_text = (
                    "gui/1/me.omico.sccache = {\n"
                    + "\tprogram = /usr/bin/env\n"
                    + "\targuments = {\n"
                    + "\t\t/usr/bin/env\n"
                    + "\t\tsccache\n"
                    + "\t}\n"
                    + f"\tstderr path = {stderr_path}\n"
                    + "\tinherited environment = {\n"
                    + "\t\tHOME => /tmp\n"
                    + "\t}\n"
                    + "\tdefault environment = {\n"
                    + "\t\tPATH => /usr/bin:/bin\n"
                    + "\t}\n"
                    + "\tenvironment = {\n"
                    + "\t\tSCCACHE_NO_DAEMON => 1\n"
                    + "\t\tSCCACHE_IDLE_TIMEOUT => 0\n"
                    + "\t\tSCCACHE_START_SERVER => 1\n"
                    + f"\t\tPATH => {loaded_path}\n"
                    + "\t\tXPC_SERVICE_NAME => me.omico.sccache\n"
                    + "\t}\n"
                    + "}\n"
                )
            _ = (root / "launchctl-service.txt").write_text(service_text)
            config = root / "chezmoi.toml"
            _ = config.write_text("")
            script = render_script(
                ROOT / "home/run_after_91-apply-sccache.fish.tmpl",
                config,
                {"chezmoi": {"os": "darwin"}},
            )
            result = subprocess.run(
                [str(FISH), "--no-config", "-c", script],
                env={
                    **os.environ,
                    "HOME": directory,
                    "PATH": str(binaries),
                    "LOADED": "1" if loaded else "0",
                    "DOMAIN_STATUS": str(domain_status),
                    "BOOTOUT_STATUS": str(bootout_status),
                    "BOOTSTRAP_STATUS": str(bootstrap_status),
                },
                capture_output=True,
                text=True,
                check=False,
            )
            calls = root / "calls"
            return result, calls.read_text().splitlines() if calls.exists() else []

    def test_shell_path_changes_do_not_change_the_launch_agent(self):
        with tempfile.TemporaryDirectory(prefix="sccache-path-") as directory:
            root = Path(directory)
            config = root / "chezmoi.toml"
            _ = config.write_text("")
            home = root / "Home & User"
            template = ROOT / "home/Library/LaunchAgents/me.omico.sccache.plist.tmpl"
            paths: list[str] = []
            for shell_path in (
                "/tmp/fnm_multishells/one/bin:/usr/bin",
                "/tmp/codex/tmp/two:/opt/homebrew/bin:/bin",
            ):
                result = subprocess.run(
                    [
                        str(CHEZMOI),
                        "--source",
                        str(ROOT),
                        "--config",
                        str(config),
                        "--override-data",
                        json.dumps({"chezmoi": {"homeDir": str(home)}}),
                        "execute-template",
                        "--file",
                        str(template),
                    ],
                    env={**os.environ, "PATH": shell_path},
                    capture_output=True,
                    check=True,
                )
                plist = plistlib.loads(result.stdout)
                path = plist["EnvironmentVariables"]["PATH"]
                assert isinstance(path, str)
                paths.append(path)
            self.assertEqual(
                paths[0].split(":"),
                [
                    str(home / ".cargo/bin"),
                    str(home / ".local/bin"),
                    "/opt/homebrew/bin",
                    "/usr/local/bin",
                    "/usr/bin",
                    "/bin",
                    "/usr/sbin",
                    "/sbin",
                ],
            )
            self.assertEqual(paths[0], paths[1])
            result, calls = self.run_agent(
                loaded=True, loaded_path=paths[0], plist_path=paths[1]
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(
                any("bootout" in call or "bootstrap" in call for call in calls)
            )
            self.assertNotIn("sccache --stop-server", calls)

    def test_loaded_job_reloads_when_the_plist_path_differs(self):
        result, calls = self.run_agent(
            loaded=True,
            loaded_path="/old/bin:/usr/bin",
            plist_path="/opt/homebrew/bin:/Library/Application Support/bin",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("launchctl bootout", "\n".join(calls))
        self.assertTrue(any(line.startswith("launchctl bootstrap") for line in calls))
        self.assertLess(
            next(index for index, line in enumerate(calls) if "bootout" in line),
            next(index for index, line in enumerate(calls) if "bootstrap" in line),
        )

    def test_loaded_job_stays_running_when_the_plist_matches(self):
        path = "/opt/homebrew/bin:/Library/Application Support/bin"
        result, calls = self.run_agent(loaded=True, loaded_path=path, plist_path=path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(
            any("bootout" in line or "bootstrap" in line for line in calls)
        )
        self.assertNotIn("sccache --stop-server", calls)

    def test_missing_service_bootstraps_without_booting_out(self):
        result, calls = self.run_agent(loaded=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any("bootout" in line for line in calls))
        self.assertTrue(any(line.startswith("launchctl bootstrap") for line in calls))
        self.assertIn("sccache --stop-server", calls)

    def test_unreadable_loaded_job_reloads(self):
        result, calls = self.run_agent(loaded=True, service_text="not a launchd job\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any(line.startswith("launchctl bootstrap") for line in calls))

    def test_bootstrap_failure_is_returned(self):
        result, calls = self.run_agent(loaded=False, bootstrap_status=7)
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertTrue(any(line.startswith("launchctl bootstrap") for line in calls))

    def test_headless_session_skips_launchd(self):
        result, calls = self.run_agent(domain_status=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("sccache will load at the next graphical login.", result.stdout)
        self.assertFalse(any("bootstrap" in line for line in calls))


if __name__ == "__main__":
    _ = unittest.main()
