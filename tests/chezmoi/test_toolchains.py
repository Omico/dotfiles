"""Check shell toolchain boundaries using isolated homes and real archive formats."""

import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from typing_extensions import override

ROOT = Path(__file__).resolve().parents[2]
FUNCTIONS = ROOT / "home/dot_config/fish/exact_functions"
FISH = shutil.which("fish")


@unittest.skipUnless(FISH, "fish is required")
class ShellToolchainTests(unittest.TestCase):
    def __init__(self, methodName: str = "runTest") -> None:
        super().__init__(methodName)
        self.temporary: tempfile.TemporaryDirectory[str]
        self.root: Path
        self.binaries: Path
        self.env: dict[str, str]

    @override
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="shell-toolchain-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.binaries = self.root / "bin"
        self.binaries.mkdir()
        self.env = {
            **os.environ,
            "HOME": str(self.root),
            "PATH": str(self.binaries),
            "XDG_CONFIG_HOME": str(self.root / "config"),
        }

    def executable(self, name: str, body: str):
        path = self.binaries / name
        _ = path.write_text(body)
        path.chmod(0o755)

    def run_fish(
        self,
        function: str,
        command: str,
        *,
        cwd: Path | None = None,
        input_text: str | None = None,
    ):
        return subprocess.run(
            [
                str(FISH),
                "--no-config",
                "-c",
                f"source {shlex.quote(str(FUNCTIONS / function))}\n" + command,
            ],
            env=self.env,
            cwd=cwd,
            input=input_text,
            text=True,
            capture_output=True,
            check=False,
        )

    @unittest.skipUnless(shutil.which("jq"), "jq is required")
    def test_warp_stops_at_the_first_failed_step(self):
        (self.binaries / "jq").symlink_to(str(shutil.which("jq")))
        commands = [
            "brew install --cask cloudflare-warp",
            "warp-cli registration new",
            "warp-cli connect",
            "warp-cli mode warp+doh",
            "warp-cli tunnel host add *.tailscale.com",
            "curl",
            "warp-cli tunnel ip add 192.0.2.1",
            "warp-cli tunnel ip add 2001:db8::1",
        ]
        script = """function step
    echo "$argv" >> "$HOME/log"
    test "$argv" != "$FAIL"; or return 7
end
function brew; step brew $argv; end
function warp-cli; step warp-cli $argv; end
function curl; step curl; and echo "$MAP"; end
setup-cloudflare-warp
"""
        log = self.root / "log"
        valid = (
            '{"Regions":{"1":{"Nodes":[{"IPv4":"192.0.2.1"},{"IPv6":"2001:db8::1"}]}}}'
        )
        for index, failure in enumerate([*commands, ""]):
            with self.subTest(failure=failure):
                log.unlink(missing_ok=True)
                self.env.update(FAIL=failure, MAP=valid)
                result = self.run_fish(
                    "exact_darwin/setup-cloudflare-warp.fish", script
                )
                self.assertEqual(result.returncode, 7 if failure else 0, result.stderr)
                self.assertEqual(log.read_text().splitlines(), commands[: index + 1])

        for invalid in ("{", '{"Regions":{}}', ""):
            with self.subTest(invalid=invalid):
                log.unlink(missing_ok=True)
                self.env.update(FAIL="", MAP=invalid)
                result = self.run_fish(
                    "exact_darwin/setup-cloudflare-warp.fish", script
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(log.read_text().splitlines(), commands[:6])

    def test_pnpm_home_matches_installer_precedence(self):
        for platform, home, data, expected in (
            ("darwin", "/custom", "/data", "/custom"),
            ("darwin", "", "/data", "/data/pnpm"),
            ("darwin", "", "", f"{self.root}/Library/pnpm"),
            ("linux", "", "", f"{self.root}/.local/share/pnpm"),
        ):
            with self.subTest(platform=platform, home=home, data=data):
                self.env.update(
                    fish_platform=platform, PNPM_HOME=home, XDG_DATA_HOME=data
                )
                result = self.run_fish(
                    "../exact_conf.d/99-pnpm.fish", 'echo "$PNPM_HOME" "$PATH[1]"'
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, f"{expected} {expected}/bin\n")

    def check_pnpm(self, setup: str):
        _ = self.env.pop("PNPM_HOME", None)
        _ = self.env.pop("XDG_DATA_HOME", None)
        self.env["fish_platform"] = "darwin"
        conf = self.root / "config/fish/conf.d"
        conf.mkdir(parents=True, exist_ok=True)
        _ = shutil.copy2(FUNCTIONS.parent / "exact_conf.d/99-pnpm.fish", conf)
        result = self.run_fish(
            "../exact_conf.d/00-core-functions.fish",
            f"""
            {setup}
            source {shlex.quote(str(FUNCTIONS / "pnpm.fish"))}
            pnpm --version; or exit 1
            /bin/sh -c 'pnpm child'
            """,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "--version\nchild\n")

    def test_pnpm_installed_by_another_shell_after_startup(self):
        self.check_pnpm("""
            source "$__fish_config_dir/conf.d/99-pnpm.fish"
            /bin/mkdir -p "$PNPM_HOME/bin"
            /bin/ln -s /bin/echo "$PNPM_HOME/bin/pnpm"
        """)

    def test_pnpm_first_use_before_shell_restart(self):
        self.env["PATH"] += ":/usr/bin:/bin"
        self.executable(
            "curl",
            """#!/bin/sh
cat <<'EOF'
test "$PNPM_NO_MODIFY_PATH" = 1 || exit 1
mkdir -p "$PNPM_HOME/bin"
ln -s /bin/echo "$PNPM_HOME/bin/pnpm"
EOF
""",
        )
        for setup in ("", 'set -gx PNPM_HOME "$HOME/custom"'):
            with self.subTest(setup=setup):
                self.check_pnpm(setup)

    def test_incomplete_installers_never_run(self):
        self.executable(
            "curl",
            """#!/bin/sh
echo 'echo executed > "$HOME/marker"'
exit 18
""",
        )
        for shell in ("sh", "bash"):
            (self.binaries / shell).symlink_to("/bin/" + shell)
        core = FUNCTIONS.parent / "exact_conf.d/00-core-functions.fish"
        for tool in ("apm", "bun", "codex", "elan", "mise", "rustup", "uv"):
            with self.subTest(tool=tool):
                result = self.run_fish(
                    f"{tool}.fish",
                    f"source {shlex.quote(str(core))}\n__{tool}_install /bin/true",
                )
                self.assertEqual(result.returncode, 18, result.stderr)
                self.assertFalse((self.root / "marker").exists())

    def test_mise_startup_uses_path_without_installing(self):
        snippets = FUNCTIONS.parent / "exact_conf.d"
        startup = (
            f"source {shlex.quote(str(snippets / '00-core-functions.fish'))}\n"
            f"source {shlex.quote(str(snippets / '20-mise.fish'))}"
        )
        missing = self.run_fish("mise.fish", startup)
        self.assertEqual(missing.returncode, 0, missing.stderr)
        self.executable("mise", '#!/bin/sh\necho "echo mise $*"\n')
        found = self.run_fish("mise.fish", startup)
        self.assertEqual(found.returncode, 0, found.stderr)
        self.assertEqual(found.stdout.strip(), "mise activate fish")

    def test_reload_checks_syntax_before_sourcing(self):
        config = self.root / "config/fish"
        snippets = config / "conf.d"
        snippets.mkdir(parents=True)
        _ = (config / "config.fish").write_text("echo loaded\n")
        broken = snippets / "broken.fish"
        _ = broken.write_text("if true\n")
        result = self.run_fish("fish-reload.fish", "fish-reload")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        _ = broken.write_text("return 7\n")
        result = self.run_fish("fish-reload.fish", "fish-reload")
        self.assertEqual(result.returncode, 7)
        self.assertNotIn("Configuration reloaded", result.stdout)
        _ = broken.write_text("echo ready\n")
        result = self.run_fish("fish-reload.fish", "fish-reload")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("loaded\nready", result.stdout)

    def test_brew_backup_only_commits_brewfile(self):
        repo = self.root / ".local/share/chezmoi"
        repo.mkdir(parents=True)
        self.env.update(
            PATH=str(self.binaries) + os.pathsep + os.environ["PATH"],
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_AUTHOR_NAME="Test",
            GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.invalid",
        )

        def git(*args: str):
            return subprocess.check_output(
                ["git", *args], cwd=repo, env=self.env, text=True
            ).strip()

        _ = git("init", "-q")
        _ = (repo / "Brewfile").write_text("old")
        _ = git("add", "Brewfile")
        _ = git("commit", "-qm", "Initial")
        _ = (repo / "notes").write_text("staged")
        _ = git("add", "notes")
        self.executable(
            "brew", '#!/bin/sh\necho new > "$HOME/.local/share/chezmoi/Brewfile"\n'
        )
        self.executable(
            "chezmoi",
            '#!/bin/sh\nshift 2\nexec git -C "$HOME/.local/share/chezmoi" "$@"\n',
        )
        hook = repo / ".git/hooks/pre-commit"
        hook.parent.mkdir(exist_ok=True)
        _ = hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.assertNotEqual(
            self.run_fish("exact_darwin/brew.fish", "brew-backup").returncode, 0
        )
        hook.unlink()
        result = self.run_fish("exact_darwin/brew.fish", "brew-backup")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(git("diff", "--name-only", "HEAD^", "HEAD"), "Brewfile")
        self.assertEqual(git("diff", "--cached", "--name-only"), "notes")

    def test_brew_backup_stops_at_each_failed_step(self):
        self.executable(
            "brew", '#!/bin/sh\necho export >> "$HOME/calls"\nexit "$brew_status"\n'
        )
        self.executable(
            "chezmoi",
            '#!/bin/sh\necho "$3" >> "$HOME/calls"\n'
            + 'case "$3" in\n'
            + 'diff) exit "$diff_status";;\n'
            + 'add) exit "$add_status";;\n'
            + 'commit) exit "$commit_status";;\n'
            + "*) exit 99;;\nesac\n",
        )
        self.executable(
            "git",
            '#!/bin/sh\necho "$3" >> "$HOME/calls"\nexit "$diff_status"\n',
        )
        for brew, diff, add, commit, expected, calls in (
            (7, 1, 0, 0, 7, ["export"]),
            (0, 128, 0, 0, 128, ["export", "diff"]),
            (0, 1, 9, 0, 9, ["export", "diff", "add"]),
            (0, 1, 0, 11, 11, ["export", "diff", "add", "commit"]),
            (0, 0, 0, 0, 0, ["export", "diff"]),
            (0, 1, 0, 0, 0, ["export", "diff", "add", "commit"]),
        ):
            with self.subTest(brew=brew, diff=diff, add=add, commit=commit):
                (self.root / "calls").unlink(missing_ok=True)
                self.env.update(
                    brew_status=str(brew),
                    diff_status=str(diff),
                    add_status=str(add),
                    commit_status=str(commit),
                )
                result = self.run_fish("exact_darwin/brew.fish", "brew-backup")
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertEqual((self.root / "calls").read_text().splitlines(), calls)

    @unittest.skipUnless(shutil.which("git"), "git is required")
    def test_brew_backup_handles_real_git_diff_without_chezmoi_warning(self):
        git = shutil.which("git")
        assert git
        (self.binaries / "git").symlink_to(git)
        repo = self.root / ".local/share/chezmoi"
        repo.mkdir(parents=True)
        brewfile = repo / "Brewfile"
        _ = brewfile.write_text('brew "uv"\n')
        self.env.update(
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_AUTHOR_NAME="Test",
            GIT_AUTHOR_EMAIL="test@example.invalid",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.invalid",
        )
        for args in (("init",), ("add", "Brewfile"), ("commit", "-qm", "Initial")):
            _ = subprocess.run(
                [git, "-C", str(repo), *args],
                env=self.env,
                capture_output=True,
                check=True,
            )
        self.executable("brew", "#!/bin/sh\nexit 0\n")
        self.executable(
            "chezmoi",
            '#!/bin/sh\nif [ "$3" = diff ]; then\n'
            + ' echo "chezmoi: git: exit status 1" >&2\n exit 1\nfi\n'
            + 'echo "$3" >> "$HOME/calls"\n',
        )
        for changed in (False, True):
            with self.subTest(changed=changed):
                (self.root / "calls").unlink(missing_ok=True)
                _ = brewfile.write_text(
                    'brew "uv"\n' + ('brew "git"\n' if changed else "")
                )
                result = self.run_fish("exact_darwin/brew.fish", "brew-backup")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                calls = self.root / "calls"
                if changed:
                    self.assertEqual(calls.read_text().splitlines(), ["add", "commit"])
                else:
                    self.assertFalse(calls.exists())

    def test_gi_stops_at_each_failed_step(self):
        prelude = (
            "function git\n"
            + ' echo $argv[1] >> "$HOME/calls"\n'
            + ' if test "$argv[1]" = "$failed_step"; return 7; end\n'
            + ' if test "$argv[1]" = rev-parse; echo $initial_branch; end\n'
            + " return 0\nend\n"
        )
        steps = ["init", "add", "commit", "rev-parse", "branch"]
        for failed_step in (*steps, ""):
            with self.subTest(failed_step=failed_step):
                (self.root / "calls").unlink(missing_ok=True)
                self.env.update(failed_step=failed_step, initial_branch="master")
                result = self.run_fish("gi.fish", prelude + "gi", cwd=self.root)
                self.assertEqual(
                    result.returncode, 7 if failed_step else 0, result.stderr
                )
                expected = (
                    steps[: steps.index(failed_step) + 1] if failed_step else steps
                )
                self.assertEqual(
                    (self.root / "calls").read_text().splitlines(), expected
                )
        (self.root / "calls").unlink()
        self.env["initial_branch"] = "main"
        result = self.run_fish("gi.fish", prelude + "gi", cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "calls").read_text().splitlines(), steps[:-1])

    def test_gi_preserves_existing_git_when_removal_fails(self):
        (self.root / ".git").mkdir()
        result = self.run_fish(
            "gi.fish",
            "function rm; return 9; end\n"
            + 'function git; echo called > "$HOME/calls"; end\ngi',
            cwd=self.root,
            input_text="y\n",
        )
        self.assertEqual(result.returncode, 9, result.stderr)
        self.assertTrue((self.root / ".git").is_dir())
        self.assertFalse((self.root / "calls").exists())

    @unittest.skipUnless(shutil.which("git"), "git is required")
    def test_stop_sync_preserves_ignored_paths_and_dry_run(self):
        git = shutil.which("git")
        assert git
        (self.binaries / "git").symlink_to(git)
        self.executable(
            "xattr",
            f"#!{sys.executable}\nimport json, os, sys\nfrom pathlib import Path\n"
            + "with (Path(os.environ['HOME']) / 'marked').open('a') as log:\n"
            + "    log.write(json.dumps(str(Path(sys.argv[-1]))) + '\\n')\n",
        )
        repo = (self.root / "project with spaces").resolve()
        _ = subprocess.run([git, "init", "-q", str(repo)], env=self.env, check=True)
        _ = (repo / ".gitignore").write_text("ignored*/\n*.cache\n")
        names = ("ignored\nname", "ignored end\n", "ignored regular")
        for name in names:
            (repo / name).mkdir()
            _ = (repo / name / "data").write_text("ignored")
        _ = (repo / "odd\nname.cache").write_text("ignored")
        _ = (repo / "ignored").write_text("not ignored")
        _ = (repo / "odd").write_text("not ignored")
        self.env["repo"] = str(repo)
        result = self.run_fish(
            "exact_darwin/stop-sync-gitignored.fish",
            'stop-sync-gitignored --dry-run "$repo"',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / "marked").exists())
        result = self.run_fish(
            "exact_darwin/stop-sync-gitignored.fish", 'stop-sync-gitignored "$repo"'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            {
                json.loads(line)
                for line in (self.root / "marked").read_text().splitlines()
            },
            {str(repo / name) for name in (*names, "odd\nname.cache")},
        )

    def test_stop_sync_propagates_git_query_failure_without_marking(self):
        self.executable(
            "git",
            f"#!{sys.executable}\nimport os, sys\n"
            + "if 'rev-parse' in sys.argv:\n"
            + "    print(os.environ['HOME'])\n"
            + "elif os.environ['query_status'] != '0':\n"
            + "    sys.stdout.buffer.write(b'partial\\x00')\n"
            + "    sys.exit(19)\n",
        )
        self.executable("xattr", '#!/bin/sh\necho called > "$HOME/marked"\n')
        for query_status in (19, 0):
            self.env["query_status"] = str(query_status)
            for option in ("", "--dry-run"):
                result = self.run_fish(
                    "exact_darwin/stop-sync-gitignored.fish",
                    f'stop-sync-gitignored {option} "$HOME"',
                )
                self.assertEqual(result.returncode, query_status, result.stderr)
                self.assertEqual("No ignored paths" in result.stdout, query_status == 0)
                self.assertFalse((self.root / "marked").exists())

    def test_gcl_preserves_scp_paths_and_host_overrides(self):
        self.executable(
            "git",
            f"#!{sys.executable}\n"
            + "import json, os, sys\nfrom pathlib import Path\n"
            + "(Path(os.environ['HOME']) / 'calls.json').write_text(json.dumps(sys.argv[1:]))\n",
        )
        for command in ("mkdir", "dirname", "seq"):
            binary = shutil.which(command)
            assert binary
            (self.binaries / command).symlink_to(binary)
        for remote in (
            "work.example:team/repo.git",
            "git@work.example:team/repo.git",
            "ssh://git@work.example:2222/team/repo.git",
            "https://work.example/team/repo.git",
        ):
            with self.subTest(remote=remote):
                self.env["remote"] = remote
                result = self.run_fish(
                    "gcl.fish",
                    'set -g gcl_remote_host_base_dirs work.example "$HOME/clone root"\n'
                    + 'gcl "$remote" --depth=1',
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    json.loads((self.root / "calls.json").read_text()),
                    [
                        "clone",
                        "--depth=1",
                        remote,
                        str(self.root / "clone root/team/repo"),
                    ],
                )

    def test_keyring_commands_preserve_existing_files_and_report_real_state(self):
        keyring = self.root / ".local/share/keyrings/default.keyring"
        keyring.parent.mkdir(parents=True)
        prelude = (
            "function __ensure_user_dbus_env; return 0; end\n"
            + "function __gnome_keyring_require_commands; return 0; end\n"
            + "function __gnome_keyring_restart_secret_service; return 0; end\n"
            + "function __gnome_keyring_kill_stuck_secret_tool; return 0; end\n"
            + "function __gnome_keyring_login_keyring_locked; echo $mock_locked; end\n"
        )
        for command, locked, status in (
            ("gnome-keyring-restart", "false", 0),
            ("gnome-keyring-unlock", "false", 0),
            ("gnome-keyring-status", "false", 0),
            ("gnome-keyring-status --quiet", "false", 0),
            ("gnome-keyring-status --quiet", "true", 1),
            ("gnome-keyring-unlock", "true", 1),
        ):
            with self.subTest(command=command, locked=locked):
                _ = keyring.write_bytes(b"existing keyring data")
                keyring.chmod(0o600)
                self.env["mock_locked"] = locked
                result = self.run_fish(
                    "exact_linux/gnome-keyring.fish", prelude + command
                )
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(keyring.read_bytes(), b"existing keyring data")
                self.assertEqual(keyring.stat().st_mode & 0o777, 0o600)

    def test_rdp_setup_propagates_view_only_failure(self):
        prelude = (
            "function __ensure_user_dbus_env; return 0; end\n"
            + "function __grd_rdp_require_commands; return 0; end\n"
            + "function gnome-keyring-status; return 0; end\n"
            + "function isatty; return 0; end\n"
            + "function __grd_rdp_timeout\n"
            + ' printf "%s\\n" "$argv" >> "$HOME/calls"\n'
            + " if contains -- disable-view-only $argv; return $view_status; end\n"
            + " return 0\nend\n"
        )
        for status in (7, 0):
            (self.root / "calls").unlink(missing_ok=True)
            self.env["view_status"] = str(status)
            result = self.run_fish(
                "exact_linux/grd-rdp.fish",
                prelude + "grd-rdp-set-credentials testuser",
                input_text="synthetic-password\n",
            )
            self.assertEqual(result.returncode, status, result.stderr)
            calls = (self.root / "calls").read_text()
            self.assertIn("disable-view-only", calls)
            self.assertEqual("systemctl --user restart" in calls, status == 0)
            self.assertEqual("grdctl status" in calls, status == 0)

    def test_gradle_respects_directory_and_file_git_boundaries(self):
        self.executable("gradle", '#!/bin/sh\nprintf "GLOBAL %s\\n" "$*"\n')
        for command in ("dirname",):
            binary = shutil.which(command)
            assert binary
            (self.binaries / command).symlink_to(binary)
        outside = self.root / "gradlew"
        _ = outside.write_text("#!/bin/sh\necho OUTSIDE\n")
        outside.chmod(0o755)
        for boundary in ("directory", "file"):
            repo = self.root / boundary
            nested = repo / "nested"
            nested.mkdir(parents=True)
            git = repo / ".git"
            if boundary == "file":
                _ = git.write_text("gitdir: /unused\n")
            else:
                git.mkdir()
            result = self.run_fish(
                "gradle-or-gradlew.fish", "gradle-or-gradlew --version", cwd=nested
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "GLOBAL --version")
            wrapper = repo / "gradlew"
            _ = wrapper.write_text('#!/bin/sh\nprintf "LOCAL %s\\n" "$*"\n')
            wrapper.chmod(0o755)
            result = self.run_fish(
                "gradle-or-gradlew.fish", "gradle-or-gradlew test", cwd=nested
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("LOCAL test", result.stdout)
            self.assertNotIn("OUTSIDE", result.stdout)

    def test_missing_jenv_returns_failure_without_exiting_the_shell(self):
        result = self.run_fish(
            "exact_darwin/update-jenv.fish",
            'update-jenv; set -l result $status; echo "SURVIVED=$result"',
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "SURVIVED=1")
        self.assertIn("jEnv not installed", result.stderr)

    def test_gitkraken_passes_literal_project_paths_without_executing_them(self):
        app = self.root / "GitKraken.app"
        binary = app / "Contents/MacOS/GitKraken"
        binary.parent.mkdir(parents=True)
        _ = binary.write_text(
            f"#!{sys.executable}\n"
            + "import json, os, sys\nfrom pathlib import Path\n"
            + "(Path(os.environ['HOME']) / 'calls.json').write_text(json.dumps(sys.argv[1:]))\n"
        )
        binary.chmod(0o755)
        realpath = shutil.which("realpath")
        assert realpath
        (self.binaries / "realpath").symlink_to(realpath)
        self.executable("touch", '#!/bin/sh\necho executed > "$HOME/injected"\n')
        self.env["GITKRAKEN_APP_PATH"] = str(app)
        for name in (
            "project with spaces",
            "project; touch marker",
            "project(touch marker)",
        ):
            directory = self.root / name
            directory.mkdir()
            self.env["project_path"] = str(directory)
            result = self.run_fish(
                "exact_darwin/gitkraken.fish",
                'gitkraken "$project_path"; set -l result $status; wait; exit $result',
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((self.root / "injected").exists())
            self.assertEqual(
                json.loads((self.root / "calls.json").read_text()),
                ["-p", str(directory.resolve())],
            )

    @unittest.skipUnless(shutil.which("jq"), "jq is required")
    def test_flutter_installs_linux_wsl_and_macos_archives(self):
        for platform in ("linux", "wsl", "darwin"):
            with self.subTest(platform=platform):
                result = self.run_flutter(platform)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Latest stable Flutter version: 1.2.3 (", result.stdout)
                self.assertTrue((self.root / "flutter/bin/flutter").exists())
                self.assertEqual(
                    (self.root / "calls").read_text().splitlines(),
                    ["--disable-analytics", "--disable-analytics", "upgrade"],
                )
                downloads = (self.root / "downloads").read_text().splitlines()
                self.assertEqual(len(downloads), 2)
                self.assertEqual(len(set(downloads)), 2)
                for destination in downloads:
                    self.assertEqual(Path(destination).parent, self.root / "temp files")
                self.assertEqual(list((self.root / "temp files").iterdir()), [])

    @unittest.skipUnless(shutil.which("jq"), "jq is required")
    def test_flutter_reports_corrupt_archives(self):
        for platform in ("linux", "darwin"):
            with self.subTest(platform=platform):
                result = self.run_flutter(platform, corrupt=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Failed to extract Flutter archive", result.stderr)
                self.assertFalse((self.root / "calls").exists())
                self.assertEqual(list((self.root / "temp files").iterdir()), [])

    @unittest.skipUnless(shutil.which("jq"), "jq is required")
    def test_flutter_parallel_installs_use_distinct_temporary_files(self):
        temporary = self.root / "shared temp files"
        workers = [ShellToolchainTests(), ShellToolchainTests()]
        for worker in workers:
            worker.setUp()
            self.addCleanup(worker.doCleanups)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(worker.run_flutter, "darwin", temporary=temporary)
                for worker in workers
            ]
            for future in futures:
                result = future.result()
                self.assertEqual(result.returncode, 0, result.stderr)
        downloads = [
            path
            for worker in workers
            for path in (worker.root / "downloads").read_text().splitlines()
        ]
        self.assertEqual(len(downloads), 4)
        self.assertEqual(len(set(downloads)), 4)
        self.assertTrue(all(Path(path).parent == temporary for path in downloads))
        self.assertEqual(list(temporary.iterdir()), [])

    @unittest.skipUnless(shutil.which("jq"), "jq is required")
    def test_flutter_stops_when_temporary_file_creation_fails(self):
        for allocation, kind in ((1, "manifest"), (2, "archive")):
            with self.subTest(allocation=allocation):
                result = self.run_flutter("darwin", fail_tempfile=allocation)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(
                    f"Failed to create Flutter {kind} temporary file", result.stderr
                )
                downloads = self.root / "downloads"
                self.assertEqual(
                    len(downloads.read_text().splitlines())
                    if downloads.exists()
                    else 0,
                    allocation - 1,
                )
                self.assertFalse((self.root / "calls").exists())
                self.assertEqual(list((self.root / "temp files").iterdir()), [])

    def run_flutter(
        self,
        platform: str,
        *,
        corrupt: bool = False,
        fail_tempfile: int | None = None,
        temporary: Path | None = None,
    ):
        shutil.rmtree(self.root / "flutter", ignore_errors=True)
        (self.root / "calls").unlink(missing_ok=True)
        (self.root / "downloads").unlink(missing_ok=True)
        (self.root / "allocations").unlink(missing_ok=True)
        temporary = temporary or self.root / "temp files"
        temporary.mkdir(exist_ok=True)
        self.env["TMPDIR"] = str(temporary)
        for command in ("jq", "tar", "xz", "unzip", "mktemp", "rm", "head"):
            binary = shutil.which(command)
            assert binary
            target = self.binaries / command
            if not target.exists():
                target.symlink_to(binary)
        if fail_tempfile is not None:
            (self.binaries / "mktemp").unlink()
            self.executable(
                "mktemp",
                f"#!{sys.executable}\n"
                + "import os, sys\nfrom pathlib import Path\n"
                + "counter = Path(os.environ['HOME']) / 'allocations'\n"
                + "count = int(counter.read_text()) + 1 if counter.exists() else 1\n"
                + "counter.write_text(str(count))\n"
                + f"if count == {fail_tempfile}: sys.exit(73)\n"
                + f"os.execv({shutil.which('mktemp')!r}, ['mktemp', *sys.argv[1:]])\n",
            )
        self.executable("uname", "#!/bin/sh\necho arm64\n")
        archive = (
            "flutter_macos.zip" if platform == "darwin" else "flutter_linux.tar.xz"
        )
        _ = (self.root / "manifest.json").write_text(
            json.dumps(
                {
                    "base_url": "https://example.invalid/flutter",
                    "releases": [
                        {
                            "archive": archive,
                            "version": "1.2.3",
                            "dart_sdk_arch": "arm64",
                            "channel": "stable",
                        }
                    ],
                }
            )
        )
        binary_body = b'#!/bin/sh\necho "$*" >> "$HOME/calls"\n'
        bundle = self.root / "bundle"
        if corrupt:
            _ = bundle.write_bytes(b"not an archive")
        elif platform == "darwin":
            with zipfile.ZipFile(bundle, "w") as zipped:
                info = zipfile.ZipInfo("flutter/bin/flutter")
                info.external_attr = 0o100755 << 16
                zipped.writestr(info, binary_body)
        else:
            with tarfile.open(bundle, "w:xz") as tar:
                info = tarfile.TarInfo("flutter/bin/flutter")
                info.mode = 0o755
                info.size = len(binary_body)
                tar.addfile(info, io.BytesIO(binary_body))
        self.executable(
            "curl",
            f"#!{sys.executable}\n"
            + "import os, shutil, sys\nfrom pathlib import Path\n"
            + "args = sys.argv[1:]\n"
            + "destination = args[args.index('-o') + 1]\n"
            + "with (Path(os.environ['HOME']) / 'downloads').open('a') as log:\n"
            + "    log.write(destination + '\\n')\n"
            + "source = 'manifest.json' if any(arg.endswith('.json') for arg in args) else 'bundle'\n"
            + "shutil.copyfile(Path(os.environ['HOME']) / source, destination)\n",
        )
        return self.run_fish(
            "flutter-init.fish",
            f"set -g fish_platform {platform}\n"
            + "function fish_add_path_if_exists; fish_add_path --path $argv; end\n"
            + "flutter-init; or exit $status\n"
            + "flutter-init",
        )


if __name__ == "__main__":
    _ = unittest.main()
