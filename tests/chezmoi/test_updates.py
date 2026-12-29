"""Verify rendered update scripts propagate failures to chezmoi."""

import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
    def setUp(self):
        directory = self.enterContext(
            tempfile.TemporaryDirectory(prefix="sccache-agent-")
        )
        self.home = Path(directory).resolve()
        self.bin = self.home / "Tools & Utilities"
        self.bin.mkdir()
        for name in ("id", "mkdir", "plutil", "mktemp", "mv", "rm", "cmp"):
            binary = shutil.which(name)
            if binary is None:
                self.skipTest(f"{name} is required")
            (self.bin / name).symlink_to(binary)

        self.program = self.bin / "sccache"
        self.program.write_text('#!/bin/sh\necho "$0 $*" >> "$HOME/calls"\n')
        self.program.chmod(0o755)
        launchctl = self.bin / "launchctl"
        launchctl.write_text(
            """#!/bin/sh
case "$1" in
    print)
        case "$2" in
            */me.omico.sccache) /bin/cat "$HOME/job" ;;
            *) exit "${DOMAIN_STATUS:-0}" ;;
        esac ;;
    bootout) echo "$*" >> "$HOME/calls"; exit "${BOOTOUT_STATUS:-0}" ;;
    bootstrap) echo "$*" >> "$HOME/calls"; exit "${BOOTSTRAP_STATUS:-0}" ;;
    *) exit 1 ;;
esac
"""
        )
        launchctl.chmod(0o755)
        config = self.home / "chezmoi.toml"
        config.touch()
        self.script = render_script(
            ROOT / "home/run_after_91-apply-sccache.fish.tmpl",
            config,
            {"chezmoi": {"os": "darwin", "homeDir": str(self.home)}},
        )
        self.plist = self.home / "Library/LaunchAgents/me.omico.sccache.plist"
        self.stderr = self.home / "Library/Logs/sccache.log"
        domain = f"gui/{os.getuid()}"
        self.bootout = f"bootout {domain}/me.omico.sccache"
        self.bootstrap = f"bootstrap {domain} {self.plist}"
        self.stop = f"{self.program} --stop-server"
        self.job = f"""{domain}/me.omico.sccache = {{
    program = {self.program}
    arguments = {{
        {self.program}
    }}
    stderr path = {self.stderr}
    inherited environment = {{
        SCCACHE_IDLE_TIMEOUT => 0
    }}
    default environment = {{
        PATH => /usr/bin:/bin
    }}
    environment = {{
        SCCACHE_NO_DAEMON => 1
        SCCACHE_IDLE_TIMEOUT => 0
        SCCACHE_START_SERVER => 1
        XPC_SERVICE_NAME => me.omico.sccache
    }}
}}
"""

    def run_agent(
        self,
        expected_calls: list[str],
        job: str | None = None,
        *,
        status: int = 0,
        **env: str,
    ):
        service = self.home / "job"
        if job is None:
            service.unlink(missing_ok=True)
        else:
            service.write_text(job)
        calls = self.home / "calls"
        calls.write_text("")
        result = subprocess.run(
            [str(FISH), "--no-config", "-c", self.script],
            cwd=self.home,
            env={
                "HOME": str(self.home),
                "CHEZMOI_SOURCE_DIR": str(ROOT / "home"),
                "PATH": str(self.bin),
                **env,
            },
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertEqual(calls.read_text().splitlines(), expected_calls)
        return result

    def check_plist(self, program: Path):
        job = plistlib.loads(self.plist.read_bytes())
        self.assertEqual(job["ProgramArguments"], [str(program)])
        self.assertEqual(job["StandardErrorPath"], str(self.stderr))
        self.assertEqual(
            job["EnvironmentVariables"],
            {
                "SCCACHE_START_SERVER": "1",
                "SCCACHE_NO_DAEMON": "1",
                "SCCACHE_IDLE_TIMEOUT": "0",
            },
        )

    def test_new_cargo_install_is_found_outside_the_initial_path(self):
        cargo = self.home / ".cargo/bin/sccache"
        cargo.parent.mkdir(parents=True)
        self.program.rename(cargo)
        self.run_agent([f"{cargo} --stop-server", self.bootstrap])
        self.check_plist(cargo)

    def test_missing_sccache_skips_setup(self):
        self.program.unlink()
        self.run_agent([])
        self.assertFalse(self.plist.exists())

    def test_directory_at_plist_path_fails_before_stopping_the_job(self):
        self.plist.mkdir(parents=True)
        result = self.run_agent([], self.job, status=1)
        self.assertIn("directory", result.stderr)
        self.assertEqual(list(self.plist.iterdir()), [])

    def test_changed_shell_path_preserves_the_plist_and_running_job(self):
        self.run_agent([self.stop, self.bootstrap], PATH=self.bin.name)
        self.check_plist(self.program)
        before = self.plist.stat()
        self.run_agent([], self.job, PATH=f"{self.home}/other:{self.bin}")
        self.assertEqual(self.plist.stat().st_ino, before.st_ino)
        self.assertEqual(self.plist.stat().st_mtime_ns, before.st_mtime_ns)

    def test_loaded_job_reloads_when_launch_settings_differ(self):
        for old, new in (
            ("program = ", "program = /old"),
            (f"        {self.program}", "        /old/sccache"),
            (f"        {self.program}", f"        {self.program}\n        extra"),
            ("stderr path = ", "stderr path = /old"),
            ("SCCACHE_NO_DAEMON => 1", "SCCACHE_NO_DAEMON => 0"),
            (
                "SCCACHE_IDLE_TIMEOUT => 0\n        SCCACHE_START_SERVER",
                "SCCACHE_START_SERVER",
            ),
            ("    environment = {", "    default environment = {"),
            ("SCCACHE_START_SERVER => 1", ""),
            ("    }\n}\n", ""),
        ):
            with self.subTest(setting=old, replacement=new):
                self.assertEqual(self.job.count(old), 1)
                self.run_agent(
                    [self.bootout, self.stop, self.bootstrap],
                    self.job.replace(old, new),
                )

    def test_unreadable_loaded_job_reloads(self):
        self.run_agent([self.bootout, self.stop, self.bootstrap], "not a launchd job\n")

    def test_plist_read_failure_leaves_the_running_job_alone(self):
        self.run_agent([self.stop, self.bootstrap])
        plutil = self.bin / "plutil"
        real = plutil.readlink()
        plutil.unlink()
        plutil.write_text(
            f'#!/bin/sh\n[ "$1" != -extract ] || exit 7\nexec "{real}" "$@"\n'
        )
        plutil.chmod(0o755)
        self.run_agent([], self.job, status=7)

    def test_bootout_failure_is_retried_even_when_the_plist_is_current(self):
        stale = self.job.replace(str(self.program), "/old/sccache")
        self.run_agent([self.bootout], stale, status=7, BOOTOUT_STATUS="7")
        self.check_plist(self.program)
        self.run_agent([self.bootout, self.stop, self.bootstrap], stale)

    def test_bootstrap_failure_is_retried_without_booting_out(self):
        self.run_agent([self.stop, self.bootstrap], status=7, BOOTSTRAP_STATUS="7")
        self.run_agent([self.stop, self.bootstrap])

    def test_headless_session_prepares_the_next_login(self):
        result = self.run_agent([], DOMAIN_STATUS="1")
        self.assertIn("sccache will load at the next graphical login.", result.stdout)
        self.check_plist(self.program)


if __name__ == "__main__":
    _ = unittest.main()
