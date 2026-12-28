"""Check Fish sources and rendered scripts without applying dotfiles."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from .support import ROOT, render_script

HOME = ROOT / "home"
FUNCTIONS = HOME / "dot_config/fish/exact_functions"
FISH = shutil.which("fish")
SCRIPTS = sorted(
    path
    for base in (HOME, ROOT / "app-settings", ROOT / "scripts")
    for path in base.rglob("*.fish")
    if ".chezmoitemplates" not in path.parts
)
SCRIPTS.extend(
    path
    for path in (HOME / "dot_local/bin").glob("executable_*")
    if path.read_bytes().startswith(b"#!/usr/bin/env fish")
)
TEMPLATES = sorted(HOME.rglob("*.fish.tmpl"))


def check_syntax(script: str, platform: str) -> None:
    assert FISH, "Install fish to verify Fish syntax"
    result = subprocess.run(
        [FISH, "--no-config", "--no-execute"],
        input=script,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"{platform}: {result.stderr}"


@pytest.mark.parametrize(
    "source", SCRIPTS, ids=[str(p.relative_to(ROOT)) for p in SCRIPTS]
)
def test_fish_source(source: Path) -> None:
    check_syntax(source.read_text(), source.name)


@pytest.mark.parametrize(
    "source", TEMPLATES, ids=[str(p.relative_to(HOME)) for p in TEMPLATES]
)
def test_fish_template(
    source: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "chezmoi.toml"
    _ = config.write_text('[data]\nenvironment = "external"\n')
    # Version probes must not start the user's shell or invoke installed CLIs.
    chezmoi = shutil.which("chezmoi")
    assert chezmoi, "Install chezmoi to render Fish templates"
    (tmp_path / "chezmoi").symlink_to(chezmoi)
    (tmp_path / "fish").symlink_to("/usr/bin/true")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))

    if source.name == "run_onchange_after_30-codex-userns.fish.tmpl":
        # Exercise the AppArmor body even on hosts without Linux sysfs.
        enabled = tmp_path / "enabled"
        _ = enabled.write_text("Y")
        (tmp_path / "apparmor_parser").symlink_to("/usr/bin/true")
        template = source.read_text().replace(
            "/sys/module/apparmor/parameters/enabled", str(enabled)
        )
        source = tmp_path / source.name
        _ = source.write_text(
            template.replace('stat "/etc/apparmor.d"', f'stat "{tmp_path}"')
        )

    rendered = False
    for platform, arch in (
        ("darwin", "arm64"),
        ("linux", "amd64"),
        ("linux", "arm64"),
        ("wsl", "amd64"),
    ):
        linux = platform != "darwin"
        data = {
            "os": "linux" if linux else "darwin",
            "arch": arch,
            "osRelease": {
                "id": "ubuntu" if linux else "",
                "ubuntuCodename": "noble" if linux else "",
            },
            "kernel": {"osrelease": "microsoft" if platform == "wsl" else platform},
            "homeDir": str(tmp_path),
        }
        script = render_script(source, config, {"chezmoi": data})
        if script.strip():
            check_syntax(script, f"{platform}/{arch}")
            rendered = True
    assert rendered, "No platform produced a script to check"


def test_public_fish_commands_match_docs() -> None:
    commands = {
        match[1]
        for source in [*SCRIPTS, *TEMPLATES]
        if FUNCTIONS in source.parents
        for match in re.finditer(r"^function\s+(\S+)", source.read_text(), re.MULTILINE)
        if not match[1].startswith("__")
    }
    documented = {
        match[1]
        for page in (ROOT / "docs/src/commands").glob("*.md")
        for match in re.finditer(r"^#{2,3} `([^`]+)`", page.read_text(), re.MULTILINE)
    }
    assert commands == documented
