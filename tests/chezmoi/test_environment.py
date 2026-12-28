"""Exercise native init, apply and update with a temporary source and HOME."""

import os
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from tests.chezmoi.support import ROOT

CHEZMOI = shutil.which("chezmoi")
pytestmark = pytest.mark.skipif(not CHEZMOI, reason="chezmoi is required")


def executable(path: Path, body: str):
    _ = path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)


@pytest.fixture
def machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    home = tmp_path / "home"
    source = home / ".local/share/chezmoi"
    config = home / ".config/chezmoi/chezmoi.toml"
    config.parent.mkdir(parents=True)
    binaries = home / "Homebrew bin"
    binaries.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local/share"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(home / ".cache"))
    monkeypatch.setenv("PATH", f"{binaries}:/usr/bin:/bin")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.delenv("DOTFILES_ENVIRONMENT", raising=False)
    monkeypatch.delenv("DOTFILES_INSTALL", raising=False)
    monkeypatch.delenv("CHEZMOI_CONFIG", raising=False)
    monkeypatch.delenv("TEST_LOGIN", raising=False)
    executable(
        binaries / "gh",
        'echo called >> "$HOME/gh-calls"\n'
        'test "$1 $2 $3 $4" = "api --hostname github.com user" || exit 1\n'
        'test -n "$TEST_LOGIN" || exit 1\nprintf "%s\\n" "$TEST_LOGIN"',
    )
    # Run the TOML editor in the test interpreter without downloading dependencies.
    executable(binaries / "uv", f'shift 3\nexec "{sys.executable}" "$@"')
    assert CHEZMOI
    (binaries / "chezmoi").symlink_to(CHEZMOI)
    for name in (
        ".chezmoiroot",
        "home/.chezmoi.toml.tmpl",
        "home/.chezmoiignore.tmpl",
        "home/.chezmoitemplates/check-environment-init",
        "home/.chezmoitemplates/environment",
        "scripts/chezmoi-config.py",
    ):
        dest = source / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        _ = shutil.copyfile(ROOT / name, dest)
    _ = (source / "home/dot_probe.tmpl").write_text(
        "{{ .environment }} {{ .chezmoi.command }}"
    )
    _ = (source / "home/run_before_probe").write_text(
        '#!/bin/sh\necho ran >> "$HOME/runs"\n'
    )
    _ = run("git", "init", "-q", source)
    monkeypatch.chdir(source)
    return config


def run(*args: str | Path, check: bool = True):
    return subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=check,
        timeout=15,
    )


def recovery(stderr: str, command: str):
    matches = [line.strip() for line in stderr.splitlines() if line.endswith(command)]
    assert len(matches) == 1, stderr
    return matches[0]


def assert_recovery(stderr: str, tool: str, args: str):
    assert shlex.split(recovery(stderr, args)) == [shutil.which(tool), *args.split()]


def assert_edit_config(stderr: str, config: Path):
    assert shlex.split(recovery(stderr, "edit-config")) == [
        shutil.which("chezmoi"),
        "-c",
        str(config),
        "edit-config",
    ]


def assert_external_retry(stderr: str):
    assert "prefix your original command with DOTFILES_ENVIRONMENT=external" in stderr
    assert "chezmoi " not in stderr.split("Cannot determine")[-1]
    assert "curl" not in stderr and "sudo" not in stderr
    assert_recovery(stderr, "gh", "auth login --hostname github.com")


@pytest.mark.parametrize(
    ("login", "expected"),
    [
        ("OMICO", "internal"),
        ("Omico-Nova-Bot", "internal"),
        ("mona-cat_octo", "external"),
    ],
)
def test_init_detects_account(
    machine: Path, monkeypatch: pytest.MonkeyPatch, login: str, expected: str
):
    monkeypatch.setenv("TEST_LOGIN", login)
    _ = run("chezmoi", "init")
    config = tomllib.loads(machine.read_text())
    assert config["data"]["environment"] == expected
    assert config["edit"]["command"] == "cursor"
    assert (Path.home() / "gh-calls").read_text() == "called\n"


def test_direct_init_retries_locally(machine: Path):
    result = run("chezmoi", "init", check=False)
    assert result.returncode != 0
    assert not machine.exists()
    assert_external_retry(result.stderr)
    _ = run("env", "DOTFILES_ENVIRONMENT=external", "chezmoi", "init")
    assert tomllib.loads(machine.read_text())["data"]["environment"] == "external"


def test_only_explicit_init_switches_a_saved_environment(
    machine: Path, monkeypatch: pytest.MonkeyPatch
):
    original = '[data] # local\nenvironment = "internal"\n'
    _ = machine.write_text(original)
    monkeypatch.setenv("DOTFILES_ENVIRONMENT", "external")
    for args in [("apply",), ("apply", "--init")]:
        _ = run("chezmoi", *args)
        assert (Path.home() / ".probe").read_text().strip() == "internal apply"
        assert machine.read_text() == original
    _ = run("chezmoi", "init", "--force")
    switched = original.replace("internal", "external")
    assert machine.read_text() == switched

    # Reusing the saved choice needs neither the TOML editor nor account detection.
    (Path.home() / "Homebrew bin/uv").unlink()
    _ = run("chezmoi", "init", "--force")
    monkeypatch.delenv("DOTFILES_ENVIRONMENT")
    _ = run("chezmoi", "init", "--force")
    assert machine.read_text() == switched
    assert not (Path.home() / "gh-calls").exists()


@pytest.mark.parametrize(
    ("operation", "assignment"),
    [("apply", 'environment = "home"\n'), ("update", "environment = false\n")],
)
def test_repair_precedes_targets_and_preserves_config(
    machine: Path, monkeypatch: pytest.MonkeyPatch, operation: str, assignment: str
):
    original = (
        '[update]\ncommand = "/bin/sh"\nargs = ["-c", "echo pull >> $HOME/pulls"]\n'
        "[data] # machine\n" + assignment + 'extra = "keep" # local\n'
    )
    _ = machine.write_text(original)
    machine.chmod(0o600)
    home = Path.home()
    result = run("chezmoi", operation, check=False)
    assert result.returncode != 0
    assert "add --init to your original command" in result.stderr
    assert f"chezmoi {operation}" not in result.stderr
    assert machine.read_text() == original
    assert not (home / "runs").exists()
    assert not (home / ".probe").exists()
    assert not (home / "gh-calls").exists()
    (home / "pulls").unlink(missing_ok=True)

    monkeypatch.setenv("DOTFILES_ENVIRONMENT", "internal")
    _ = run("chezmoi", operation, "--init")
    repaired = machine.read_text()
    assert tomllib.loads(repaired)["data"] == {
        "environment": "internal",
        "extra": "keep",
    }
    assert "# machine" in repaired and "# local" in repaired
    assert machine.stat().st_mode & 0o777 == 0o600
    assert (home / ".probe").read_text().strip() == f"internal {operation}"
    assert (home / "runs").read_text() == "ran\n"
    assert not (home / "gh-calls").exists()
    if operation == "update":
        assert (home / "pulls").read_text() == "pull\n"


def test_repair_reuses_data_section_and_local_uv(
    machine: Path, monkeypatch: pytest.MonkeyPatch
):
    uv = Path.home() / ".local/bin/uv"
    uv.parent.mkdir(parents=True)
    source = (Path.home() / "Homebrew bin/uv").rename(Path.home() / "uv")
    original = "[Data] # machine\n"
    _ = machine.write_text(original)
    monkeypatch.setenv("DOTFILES_ENVIRONMENT", "external")
    result = run("chezmoi", "apply", "--init", check=False)
    assert result.returncode != 0
    assert machine.read_text() == original
    assert_edit_config(result.stderr, machine)
    _ = source.rename(uv)
    _ = run("chezmoi", "apply", "--init")
    assert tomllib.loads(machine.read_text()) == {"Data": {"environment": "external"}}
    assert (Path.home() / ".probe").read_text().strip() == "external apply"


@pytest.mark.parametrize(
    ("extension", "original", "command"),
    [
        ("toml", '[data.environment]\nname = "dev"\n', "apply"),
        ("toml", '[data]\nenvironment = { name = "dev" }\n', "init --force"),
        ("toml", '[[data.environment]]\nname = "dev"\n', "apply --init"),
        ("toml", '[data]\nenvironment = ["dev", "prod"]\n', "apply"),
        ("toml", '[env]\nDOTFILES_ENVIRONMENT = "internal"\n', "apply --init"),
        ("toml", '[env]\nDOTFILES_ENVIRONMENT = ""\n', "init --force"),
        ("yml", "edit:\n  command: vim\n", "apply"),
        ("json", '{"edit": {"command": "vim"}}', "apply --init"),
    ],
)
def test_manual_recovery_preserves_config(
    machine: Path, extension: str, original: str, command: str
):
    config = machine.with_name(f"custom config.{extension}")
    _ = config.write_text(original)
    result = run("chezmoi", "-c", config, *command.split(), check=False)
    assert result.returncode != 0
    assert config.read_text() == original
    assert not machine.exists()
    assert_edit_config(result.stderr, config)
    assert "chezmoi apply" not in result.stderr
    assert "data.environment" in result.stderr
    assert not (Path.home() / "gh-calls").exists()
    assert not (Path.home() / "runs").exists()
    assert not (Path.home() / ".probe").exists()


def test_saved_environment_ignores_configured_override(machine: Path):
    saved = (
        '[env]\nDOTFILES_ENVIRONMENT = "internal"\n[data]\nenvironment = "external"\n'
    )
    _ = machine.write_text(saved)
    _ = run("chezmoi", "apply", "--init")
    assert machine.read_text() == saved
    assert (Path.home() / ".probe").read_text().strip() == "external apply"


def test_installer_manual_recovery_keeps_homebrew_tools_available(
    machine: Path, installer: Path
):
    config = machine.with_suffix(".yaml")
    _ = config.write_text("edit:\n  command: vim\n")
    result = run("bash", installer, check=False)
    assert result.returncode != 0
    assert_edit_config(result.stderr, config)
    assert config.read_text() == "edit:\n  command: vim\n"
    apply = recovery(result.stderr, "chezmoi apply")
    repaired = "edit:\n  command: vim\ndata:\n  environment: external\n"
    _ = config.write_text(repaired)
    binaries = Path.home() / "Homebrew bin"
    executable(binaries / "fish", "exec brew")
    executable(binaries / "brew", 'echo ran >> "$HOME/runs"')
    _ = Path("home/run_before_probe").write_text("#!/usr/bin/env fish\n")
    _ = run("env", "PATH=/usr/bin:/bin", "sh", "-c", apply)
    assert (Path.home() / "runs").read_text() == "ran\n"
    assert (Path.home() / ".probe").read_text().strip() == "external apply"
    assert config.read_text() == repaired
    assert not machine.exists()


def test_invalid_override_gives_actionable_recovery(
    machine: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("DOTFILES_ENVIRONMENT", "home")
    result = run("chezmoi", "apply", "--init", check=False)
    assert result.returncode != 0
    assert "DOTFILES_ENVIRONMENT" in result.stderr
    assert "external" in result.stderr and "internal" in result.stderr
    assert not machine.exists()
    assert not (Path.home() / "gh-calls").exists()
    assert not (Path.home() / "runs").exists()


def test_failed_detection_and_preview_do_not_change_files(
    machine: Path, monkeypatch: pytest.MonkeyPatch
):
    original = '# local\n[edit]\ncommand = "vim"\n'
    config = machine.with_name("custom config.toml")
    _ = config.write_text(original)
    monkeypatch.setenv("DOTFILES_INSTALL", "1")
    target = Path.home() / ".probe"
    args = ("chezmoi", "-c", config, "apply", "--dry-run", "--exclude=scripts", target)
    missing = run(*args, check=False)
    assert missing.returncode != 0
    assert "add --init to your original command" in missing.stderr
    assert "chezmoi apply" not in missing.stderr
    failed = run(*args, "--init", check=False)
    assert failed.returncode != 0
    assert_external_retry(failed.stderr)
    assert config.read_text() == original
    _ = run("env", "DOTFILES_ENVIRONMENT=external", *args, "--init")
    assert config.read_text() == original
    assert not machine.exists()
    assert not target.exists()
    assert not (Path.home() / "runs").exists()
    monkeypatch.setenv("TEST_LOGIN", "Omico")
    _ = run("chezmoi", "-c", config, "apply", "--init")
    assert config.read_text().startswith(original)
    assert tomllib.loads(config.read_text())["data"]["environment"] == "internal"


def commit_index():
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.org")
    _ = run("git", *identity, "commit", "-qm", "Set up checkout")


@pytest.fixture
def installer(machine: Path):
    if os.geteuid() == 0:
        pytest.skip("install rejects root")
    settings = Path("app-settings/codex/settings.internal.toml")
    settings.parent.mkdir(parents=True)
    _ = shutil.copyfile(ROOT / settings, settings)
    _ = run("git", "add", ".")
    commit_index()
    binaries = Path.home() / "Homebrew bin"
    executable(
        binaries / "uname", 'if [ "$1" = -m ]; then echo arm64; else echo Darwin; fi'
    )
    executable(binaries / "sudo", "exit 0")
    executable(binaries / "brew", 'echo "$@" >> "$HOME/brew-calls"')
    return ROOT / "install"


def test_installer_rejects_empty_init_template(machine: Path, installer: Path):
    original = '[data]\nenvironment = "internal"\nextra = "keep"\n'
    _ = machine.write_text(original)
    template = Path("home/.chezmoi.toml.tmpl")
    _ = template.write_text("")
    failed = run("bash", installer, check=False)
    assert failed.returncode != 0
    assert machine.read_text() == original
    assert str(template) in failed.stderr
    assert not (Path.home() / "runs").exists()


def test_installer_selects_environment_without_a_login(
    machine: Path, installer: Path, monkeypatch: pytest.MonkeyPatch
):
    failed = run("bash", installer, check=False)
    assert failed.returncode != 0
    assert "gh" in (Path.home() / "brew-calls").read_text().split()
    assert_recovery(failed.stderr, "gh", "auth login --hostname github.com")
    assert not machine.exists()

    executable(
        Path.home() / "Homebrew bin/curl",
        'test "$1 $2" = "-fsSL https://raw.githubusercontent.com/Omico/dotfiles/main/install" || exit 1\n'
        f"cat {shlex.quote(str(installer))}",
    )
    retry = recovery(failed.stderr, "-- --environment external")
    monkeypatch.setenv("DOTFILES_ENVIRONMENT", "internal")
    _ = run("/bin/bash", "-c", retry)
    probe = Path.home() / ".probe"
    assert probe.read_text().strip() == "external apply"
    _ = run("bash", installer)
    assert tomllib.loads(machine.read_text())["data"]["environment"] == "external"
    _ = run("bash", installer, "--environment=internal")
    assert probe.read_text().strip() == "internal apply"
    assert (Path.home() / "gh-calls").read_text() == "called\n"


def check_installer_recovery(installer: Path, command: str):
    result = run("bash", installer, "--environment", "external", check=False)
    assert result.returncode != 0
    assert_recovery(result.stderr, "chezmoi", command)
    assert not (Path.home() / "runs").exists()
    return result.stderr


@pytest.mark.parametrize("staged", [False, True])
def test_installer_rejects_apm_only_checkout(
    machine: Path, installer: Path, monkeypatch: pytest.MonkeyPatch, staged: bool
):
    # The environment helper predates the Codex split. A local copy is not proof of support.
    settings = Path("app-settings/codex/settings.internal.toml")
    _ = run("git", "rm", "--cached", settings)
    commit_index()
    if staged:
        _ = run("git", "add", settings)
    original = '[data]\nenvironment = "internal"\n'
    _ = machine.write_text(original)
    monkeypatch.chdir(Path.home())
    stderr = check_installer_recovery(installer, "git -- pull --ff-only")
    assert "local changes" in stderr and str(settings) in stderr
    assert machine.read_text() == original


@pytest.mark.parametrize(
    ("path", "cached"),
    [
        ("app-settings/codex/settings.internal.toml", True),
        ("app-settings/codex/settings.internal.toml", False),
        ("home/.chezmoitemplates/environment", False),
    ],
)
def test_installer_rejects_local_deletions(
    machine: Path, installer: Path, path: str, cached: bool
):
    if cached:
        _ = run("git", "rm", "--cached", path)
    else:
        Path(path).unlink()
    original = '[data]\nenvironment = "internal"\n'
    _ = machine.write_text(original)
    result = run("bash", installer, "--environment", "external", check=False)
    assert result.returncode != 0
    assert machine.read_text() == original
    assert path in result.stderr and "local changes" in result.stderr
    assert "pull" not in result.stderr
    assert not (Path.home() / "runs").exists()


@pytest.mark.parametrize("saved", [None, r"internal\n"])
def test_installer_accepts_legacy_retry_without_valid_saved_choice(
    machine: Path, installer: Path, monkeypatch: pytest.MonkeyPatch, saved: str | None
):
    # The previous init template recommended DOTFILES_ENVIRONMENT=external /bin/bash -c ...
    if saved is not None:
        _ = machine.write_text(f'[data]\nenvironment = "{saved}"\n')
    monkeypatch.chdir(Path.home())
    monkeypatch.setenv("DOTFILES_ENVIRONMENT", "external")
    _ = run("/bin/bash", "-c", installer.read_text())
    probe = Path.home() / ".probe"
    assert probe.read_text().strip() == "external apply"
    assert tomllib.loads(machine.read_text())["data"]["environment"] == "external"
    assert not (Path.home() / "gh-calls").exists()


def test_installer_checks_effective_selection(machine: Path, installer: Path):
    # The installed source accepts an environment but init ignores the request.
    _ = machine.write_text('[data]\nenvironment = "internal"\n')
    _ = Path("home/.chezmoi.toml.tmpl").write_text("{{ include .chezmoi.configFile }}")
    stderr = check_installer_recovery(installer, "edit-config")
    assert "external" in stderr


def test_installer_rejects_configured_override(machine: Path, installer: Path):
    original = (
        '[env]\nDOTFILES_ENVIRONMENT = "internal"\n[data]\nenvironment = "external"\n'
    )
    _ = machine.write_text(original)
    result = run("bash", installer, "--environment", "external", check=False)
    assert result.returncode != 0
    assert_edit_config(result.stderr, machine)
    assert "DOTFILES_ENVIRONMENT" in result.stderr
    assert not (Path.home() / "runs").exists()
    assert machine.read_text() == original
