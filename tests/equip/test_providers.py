"""Tests for providers, batch probing/execution, privilege elevation, and ProviderRegistry."""

from __future__ import annotations

import json
import subprocess
import unittest
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from equip.catalog.models import (
    Package,
    PackageMeta,
)
from equip.errors import EquipError
from equip.observation import InstallStatus
from equip.providers.homebrew import BrewProvider, CaskProvider
from equip.providers.linux import (
    AptProvider,
    DebProvider,
    DnfProvider,
    RpmProvider,
    ScriptProvider,
    SnapProvider,
)
from equip.providers.linux.distro import concrete_repo_url
from equip.providers.registry import default_provider_registry
from equip.providers.winget import WingetProvider
from equip.runtime import ArchName, Environment, OsName, UserPaths
from equip.spec.linux import (
    AptPinSpec,
    AptRepoSpec,
    AptSpec,
    DebSpec,
    RpmManagerSpec,
    RpmRepoSpec,
    RpmSpec,
    ScriptSpec,
    SnapSpec,
)
from pydantic import ValidationError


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


def _noop_download(_url: str, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(b"x")


def _write_armored_key(dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text("-----BEGIN PGP PUBLIC KEY BLOCK-----\n", encoding="utf-8")


def _armored_download(_url: str, dst: Path) -> None:
    _write_armored_key(dst)


def _remember_sources(cmd: Sequence[str], sources: list[str]) -> None:
    if cmd and cmd[0] == "sudo" and str(cmd[-1]).endswith(".sources"):
        sources.append(Path(cmd[-2]).read_text(encoding="utf-8"))


def _os_release_reply(
    cmd: Sequence[str], stdout: str
) -> subprocess.CompletedProcess[str] | None:
    if cmd and "/etc/os-release" in cmd[-1]:
        return _completed(cmd, stdout=stdout)
    return None


def _env(
    os_name: OsName,
    *,
    available_tools: set[str],
    runner,
    arch: ArchName = "arm64",
    is_root: bool = False,
    is_interactive: bool = True,
    download_file=None,
) -> Environment:
    base = Path("/tmp/equip-providers")
    paths = UserPaths(
        home=base,
        bin_dir=base / ".local/bin",
        cache_dir=base / ".cache/equip",
        data_dir=base / ".local/share",
        config_dir=base / ".config/equip",
        applications_dir=base / "Applications",
    )
    return Environment(
        os_name=os_name,
        arch=arch,
        paths=paths,
        runner=runner,
        which=lambda name: f"/usr/bin/{name}" if name in available_tools else None,
        is_root=is_root,
        is_interactive=is_interactive,
        download_file=download_file or _noop_download,
    )


class PrivilegeElevationTests(unittest.TestCase):
    def test_elevate_skips_prefix_when_root(self) -> None:
        # Root sessions invoke package managers directly without sudo or doas.
        env = _env(
            "linux",
            available_tools={"apt", "sudo"},
            runner=lambda argv: _completed(argv),
            is_root=True,
        )
        self.assertEqual(
            env.elevate(["apt", "install", "-y", "rg"]),
            ["apt", "install", "-y", "rg"],
        )

    def test_elevate_prefers_sudo_falls_back_to_doas_and_adds_noninteractive_flag(
        self,
    ) -> None:
        # Non-root POSIX sessions prefer sudo, fall back to doas, and pass -n when non-interactive.
        with_both = _env(
            "linux",
            available_tools={"sudo", "doas"},
            runner=lambda argv: _completed(argv),
        )
        self.assertEqual(
            with_both.elevate(["apt", "install", "-y", "rg"]),
            ["sudo", "apt", "install", "-y", "rg"],
        )

        with_doas_ni = _env(
            "linux",
            available_tools={"doas"},
            runner=lambda argv: _completed(argv),
            is_interactive=False,
        )
        self.assertEqual(
            with_doas_ni.elevate(["apt", "install", "-y", "rg"]),
            ["doas", "-n", "apt", "install", "-y", "rg"],
        )

    def test_preflight_privilege_fails_fast_when_non_interactive_sudo_requires_password(
        self,
    ) -> None:
        # Non-interactive preflight probes `sudo -n true` and raises before any mutation runs.
        env = _env(
            "linux",
            available_tools={"sudo"},
            runner=lambda argv: _completed(argv, returncode=1),
            is_interactive=False,
        )
        with self.assertRaises(EquipError) as ctx:
            env.preflight_privilege()
        self.assertIn("sudo", str(ctx.exception))


class NativeProviderTests(unittest.TestCase):
    def test_apt_batches_status_and_install_and_refreshes_index_once(self) -> None:
        # AptProvider uses one dpkg-query, one apt update, and one batched apt install.
        apt = AptProvider()
        commands: list[list[str]] = []

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            commands.append(cmd)
            if cmd[0] == "dpkg-query":
                return _completed(
                    cmd,
                    stdout=(
                        "ripgrep\tinstall ok installed\t14.1.0-1\n"
                        "removed\tdeinstall ok config-files\t1.0-1\n"
                    ),
                    returncode=1,
                )
            return _completed(cmd)

        env = _env(
            "linux",
            available_tools={"apt", "dpkg-query", "sudo"},
            runner=fake_runner,
        )
        specs = {
            "ripgrep": AptSpec(package="ripgrep"),
            "jq": AptSpec(package="jq"),
            "removed": AptSpec(package="removed"),
        }
        statuses = apt.status_many(specs, env)
        self.assertTrue(statuses["ripgrep"].installed)
        self.assertEqual(statuses["ripgrep"].version, "14.1.0-1")
        self.assertFalse(statuses["jq"].installed)
        self.assertFalse(statuses["removed"].installed)
        self.assertEqual(len(commands), 1)

        apt.prepare(
            {
                "jq": AptSpec(package="jq"),
                "git": AptSpec(package="git"),
            },
            env,
            action="install",
        )
        apt.install_many(
            {
                "jq": AptSpec(package="jq"),
                "git": AptSpec(package="git"),
            },
            env,
        )
        self.assertIn(
            ["sudo", "apt", "update", "-o", "APT::Update::Error-Mode=any"], commands
        )
        self.assertIn(["sudo", "apt", "install", "-y", "jq", "git"], commands)

    def test_apt_repo_writes_mozilla_pins_and_checks_fingerprint(self) -> None:
        # Mozilla's recommended deb install pins its origin and rejects a mismatched key.
        commands: list[list[str]] = []
        preferences: list[str] = []
        fingerprint = "35BAA0B33E9EB396F59CA838C0BA5CE6DC6315A3"

        def fake_dl(url: str, dst: Path) -> None:
            del url
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text("-----BEGIN PGP PUBLIC KEY BLOCK-----\n", encoding="utf-8")

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            commands.append(cmd)
            if cmd[:3] == ["gpg", "--show-keys", "--with-colons"]:
                return _completed(cmd, stdout=f"fpr:::::::::{fingerprint}:\n")
            if cmd[0] == "sudo" and "preferences.d" in cmd[-1]:
                preferences.append(Path(cmd[-2]).read_text(encoding="utf-8"))
            return _completed(cmd)

        repo = AptRepoSpec(
            name="equip-test-mozilla",
            uri="https://packages.mozilla.org/apt",
            key="https://packages.mozilla.org/apt/repo-signing-key.gpg",
            fingerprint=fingerprint,
            suites="mozilla",
            components="main",
            pin=[
                AptPinSpec(
                    package="*",
                    pin="origin packages.mozilla.org",
                    priority=1000,
                ),
                AptPinSpec(package="firefox", pin="release o=Ubuntu", priority=-1),
            ],
        )
        env = _env(
            "linux",
            available_tools={"apt", "dpkg", "gpg", "sudo"},
            runner=fake_runner,
            download_file=fake_dl,
        )
        AptProvider().prepare(
            {"firefox": AptSpec(package="firefox", repo=repo)},
            env,
            action="install",
        )
        self.assertEqual(
            preferences,
            [
                (
                    "Package: *\n"
                    "Pin: origin packages.mozilla.org\n"
                    "Pin-Priority: 1000\n"
                    "\n"
                    "Package: firefox\n"
                    "Pin: release o=Ubuntu\n"
                    "Pin-Priority: -1\n"
                )
            ],
        )
        self.assertIn(
            ["sudo", "apt", "update", "-o", "APT::Update::Error-Mode=any"],
            commands,
        )

        commands.clear()
        mismatch = repo.model_copy(
            update={"fingerprint": "0000000000000000000000000000000000000000"}
        )
        with self.assertRaises(EquipError):
            AptProvider().prepare(
                {"firefox": AptSpec(package="firefox", repo=mismatch)},
                env,
                action="install",
            )

    def test_ppa_source_derives_launchpad_archive_and_ubuntu_suite(self) -> None:
        # A PPA entry installs the Launchpad archive for the host Ubuntu release.
        commands: list[list[str]] = []
        downloads: list[str] = []
        sources: list[str] = []
        lookups: list[str] = []
        fingerprint = "88421E703EDC7AF54967DED473C9FCC9E2BB48DA"

        def fake_dl(url: str, dst: Path) -> None:
            downloads.append(url)
            _write_armored_key(dst)

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            commands.append(cmd)
            release = _os_release_reply(cmd, "noble\nnoble\n")
            if release is not None:
                return release
            if cmd[:3] == ["gpg", "--show-keys", "--with-colons"]:
                return _completed(cmd, stdout=f"fpr:::::::::{fingerprint}:\n")
            _remember_sources(cmd, sources)
            return _completed(cmd)

        def fake_fetch(url: str, headers: dict[str, str]) -> str:
            del headers
            lookups.append(url)
            return json.dumps({"signing_key_fingerprint": fingerprint})

        env = _env(
            "linux",
            available_tools={"apt", "dpkg", "gpg", "sudo"},
            runner=fake_runner,
            download_file=fake_dl,
        )
        env = replace(env, fetch_text=fake_fetch)
        AptProvider().prepare(
            {
                "fish": AptSpec(
                    package="fish",
                    repo=AptRepoSpec(name="fish-shell", ppa="ppa:fish-shell/release-4"),
                )
            },
            env,
            action="install",
        )
        self.assertEqual(
            lookups,
            ["https://api.launchpad.net/1.0/~fish-shell/+archive/ubuntu/release-4"],
        )
        self.assertEqual(
            downloads,
            ["https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x" + fingerprint],
        )
        self.assertEqual(
            sources,
            [
                (
                    "Types: deb\n"
                    "URIs: https://ppa.launchpadcontent.net/fish-shell/release-4/ubuntu\n"
                    "Suites: noble\n"
                    "Components: main\n"
                    "Architectures: arm64\n"
                    "Signed-By: /usr/share/keyrings/fish-shell.gpg\n"
                )
            ],
        )

        def fail_fetch(url: str, headers: dict[str, str]) -> str:
            del headers
            lookups.append(url)
            raise AssertionError(url)

        pinned = _env(
            "linux",
            available_tools={"apt", "dpkg", "gpg", "sudo"},
            runner=fake_runner,
            download_file=fake_dl,
        )
        pinned = replace(pinned, fetch_text=fail_fetch)
        lookups.clear()
        downloads.clear()
        sources.clear()
        AptProvider().prepare(
            {
                "fish": AptSpec(
                    package="fish",
                    repo=AptRepoSpec(
                        name="fish-shell",
                        ppa="fish-shell/release-4",
                        fingerprint=fingerprint,
                    ),
                )
            },
            pinned,
            action="install",
        )
        self.assertEqual(lookups, [])
        self.assertEqual(
            sources[0].splitlines()[1],
            "URIs: https://ppa.launchpadcontent.net/fish-shell/release-4/ubuntu",
        )

    def test_ppa_source_requires_an_ubuntu_codename(self) -> None:
        # The PPA suite is UBUNTU_CODENAME. Preparation stops when it is missing.
        commands: list[list[str]] = []
        lookups: list[str] = []

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            commands.append(cmd)
            return _completed(cmd)

        def fail_fetch(url: str, headers: dict[str, str]) -> str:
            del headers
            lookups.append(url)
            raise AssertionError(url)

        env = replace(
            _env(
                "linux",
                available_tools={"apt", "dpkg", "gpg", "sudo"},
                runner=fake_runner,
            ),
            fetch_text=fail_fetch,
        )
        with self.assertRaises(EquipError):
            AptProvider().prepare(
                {
                    "git": AptSpec(
                        package="git",
                        repo=AptRepoSpec(name="git-core", ppa="git-core/ppa"),
                    )
                },
                env,
                action="install",
            )
        self.assertEqual(lookups, [])
        self.assertFalse(any(str(cmd[-1]).endswith(".sources") for cmd in commands))
        self.assertNotIn(
            ["sudo", "apt", "update", "-o", "APT::Update::Error-Mode=any"],
            commands,
        )

    def test_omitted_suites_follow_the_host_release_codename(self) -> None:
        # Ubuntu uses UBUNTU_CODENAME, so the suite is noble when VERSION_CODENAME is xia.
        sources: list[str] = []

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            release = _os_release_reply(cmd, "xia\nnoble\n")
            if release is not None:
                return release
            _remember_sources(cmd, sources)
            return _completed(cmd)

        env = _env(
            "linux",
            available_tools={"apt", "dpkg", "gpg", "sudo"},
            runner=fake_runner,
            download_file=_armored_download,
        )
        AptProvider().prepare(
            {
                "docker": AptSpec(
                    package="docker-ce",
                    repo=AptRepoSpec(
                        name="docker",
                        uri="https://download.docker.com/linux/ubuntu",
                        key="https://download.docker.com/linux/ubuntu/gpg",
                        components="stable",
                    ),
                )
            },
            env,
            action="install",
        )
        self.assertEqual(
            sources,
            [
                (
                    "Types: deb\n"
                    "URIs: https://download.docker.com/linux/ubuntu\n"
                    "Suites: noble\n"
                    "Components: stable\n"
                    "Architectures: arm64\n"
                    "Signed-By: /usr/share/keyrings/docker.gpg\n"
                )
            ],
        )

    def test_path_suite_omits_components_when_they_are_not_set(self) -> None:
        sources: list[str] = []

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            _remember_sources(cmd, sources)
            return _completed(cmd)

        env = _env(
            "linux",
            available_tools={"apt", "dpkg", "gpg", "sudo"},
            runner=fake_runner,
            download_file=_armored_download,
        )
        AptProvider().prepare(
            {
                "fish": AptSpec(
                    package="fish",
                    repo=AptRepoSpec(
                        name="fish-obs",
                        uri="https://download.opensuse.org/repositories/shells:/fish/Debian_12",
                        key="https://download.opensuse.org/repositories/shells:/fish/Debian_12/Release.key",
                        suites="/",
                    ),
                )
            },
            env,
            action="install",
        )
        self.assertEqual(
            sources,
            [
                (
                    "Types: deb\n"
                    "URIs: https://download.opensuse.org/repositories/shells:/fish/Debian_12\n"
                    "Suites: /\n"
                    "Architectures: arm64\n"
                    "Signed-By: /usr/share/keyrings/fish-obs.gpg\n"
                )
            ],
        )

    def test_ppa_source_rejects_an_explicit_source(self) -> None:
        with self.assertRaises(ValidationError):
            AptRepoSpec(
                ppa="fish-shell/release-4",
                uri="https://example.com/ubuntu/",
                key="https://example.com/Release.key",
            )

    def test_ppa_source_rejects_a_partial_explicit_source(self) -> None:
        with self.assertRaises(ValidationError):
            AptRepoSpec(
                ppa="fish-shell/release-4",
                uri="https://example.com/debian/",
            )

    def test_script_check_path_uses_xdg_data_home(self) -> None:
        env = _env("linux", available_tools={"sh"}, runner=_completed)
        spec = ScriptSpec(
            url="https://fnm.vercel.app/install",
            check="fnm/fnm",
            args=["--skip-shell"],
            interpreter="bash",
        )
        provider = ScriptProvider()
        self.assertFalse(provider.status(spec, env).installed)
        installed = env.paths.data_dir / "fnm" / "fnm"
        installed.parent.mkdir(parents=True, exist_ok=True)
        installed.write_text("", encoding="utf-8")
        self.addCleanup(installed.unlink, missing_ok=True)
        self.assertTrue(provider.status(spec, env).installed)

    def test_repo_url_rejects_a_brace_token_and_keeps_releasever(self) -> None:
        # Fedora keeps $releasever. A {token} is rejected.
        self.assertEqual(
            concrete_repo_url("https://example.com/Fedora_$releasever/"),
            "https://example.com/Fedora_$releasever/",
        )
        with self.assertRaises(EquipError):
            concrete_repo_url("https://example.com/{apt_os}/")

    def test_dnf_adds_mozilla_rpm_repo(self) -> None:
        # Fedora follows Mozilla's RPM repository instructions.
        commands: list[list[str]] = []
        written: list[str] = []
        key_url = "https://packages.mozilla.org/rpm/firefox/signing-key.gpg"
        repo = RpmRepoSpec(
            name="equip-test-mozilla",
            title="Mozilla Packages",
            baseurl="https://packages.mozilla.org/rpm/firefox",
            gpgkey=key_url,
            gpgcheck=True,
            repo_gpgcheck=False,
            priority=10,
        )
        spec = RpmManagerSpec(package="firefox", repo=repo)

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            commands.append(cmd)
            if cmd[0] == "sudo" and str(cmd[-1]).endswith(".repo"):
                written.append(Path(cmd[-2]).read_text(encoding="utf-8"))
            return _completed(cmd)

        env = _env(
            "linux",
            available_tools={"dnf", "rpm", "sudo"},
            runner=fake_runner,
        )
        DnfProvider().prepare({"firefox": spec}, env, action="install")
        self.assertEqual(len(written), 1)
        self.assertIn("[equip-test-mozilla]", written[0])
        self.assertIn("name=Mozilla Packages", written[0])
        self.assertIn("baseurl=https://packages.mozilla.org/rpm/firefox", written[0])
        self.assertIn("gpgcheck=1", written[0])
        self.assertIn("repo_gpgcheck=0", written[0])
        self.assertIn(f"gpgkey={key_url}", written[0])
        self.assertIn("priority=10", written[0])
        self.assertIn(["sudo", "rpm", "--import", key_url], commands)
        self.assertIn(["sudo", "dnf", "makecache", "--refresh"], commands)

    def test_deb_provider_resolves_arch_and_installs_local_deb(self) -> None:
        # DebProvider resolves {deb_arch} URL and passes the local .deb path to apt install.
        downloaded_urls: list[str] = []
        commands: list[list[str]] = []

        def fake_dl(url: str, dst: Path) -> None:
            downloaded_urls.append(url)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(b"deb")

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            commands.append(cmd)
            if cmd[0] == "dpkg-query":
                return _completed(cmd, stdout="install ok installed\t1.0.0\n")
            return _completed(cmd)

        env = _env(
            "linux",
            arch="x86_64",
            available_tools={"apt", "dpkg-query", "sudo"},
            runner=fake_runner,
            download_file=fake_dl,
        )
        deb = DebProvider()
        spec = DebSpec(
            package="chatgpt",
            url="https://example.com/chatgpt_{deb_arch}.deb",
        )
        state, version = deb.install(spec, env)
        self.assertEqual((state, version), ("installed", "1.0.0"))
        self.assertEqual(downloaded_urls, ["https://example.com/chatgpt_amd64.deb"])
        self.assertTrue(
            any(
                cmd[:4] == ["sudo", "apt", "install", "-y"]
                and cmd[4].endswith("chatgpt.deb")
                for cmd in commands
            )
        )

    def test_rpm_provider_resolves_arch_and_installs_local_rpm(self) -> None:
        # RpmProvider maps equip arches onto RPM arches and passes the local .rpm to dnf.
        downloaded_urls: list[str] = []
        commands: list[list[str]] = []

        def fake_dl(url: str, dst: Path) -> None:
            downloaded_urls.append(url)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(b"rpm")

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            commands.append(cmd)
            if cmd[:2] == ["rpm", "-q"]:
                return _completed(cmd, stdout="chatgpt\t1.2.3\n")
            return _completed(cmd)

        spec = RpmSpec(
            package="chatgpt",
            url="https://example.com/chatgpt.{rpm_arch}.rpm",
        )
        self.assertEqual(
            spec.resolve_url("arm64"),
            "https://example.com/chatgpt.aarch64.rpm",
        )
        env = _env(
            "linux",
            arch="x86_64",
            available_tools={"dnf", "rpm", "sudo"},
            runner=fake_runner,
            download_file=fake_dl,
        )
        state, version = RpmProvider().install(spec, env)
        self.assertEqual((state, version), ("installed", "1.2.3"))
        self.assertEqual(downloaded_urls, ["https://example.com/chatgpt.x86_64.rpm"])
        self.assertTrue(
            any(
                cmd[:4] == ["sudo", "dnf", "install", "-y"]
                and cmd[4].endswith("chatgpt.rpm")
                for cmd in commands
            )
        )

    def test_script_provider_downloads_and_executes_with_args(self) -> None:
        # ScriptProvider downloads to a temporary file and executes it without piping curl to sh.
        commands: list[list[str]] = []
        env = _env(
            "linux",
            available_tools={"sh"},
            runner=lambda argv: (commands.append(list(argv)), _completed(argv))[1],
        )
        provider = ScriptProvider()
        spec = ScriptSpec(
            url="https://starship.rs/install.sh",
            check="starship",
            args=["-y"],
        )
        self.assertFalse(provider.status(spec, env).installed)
        state, _ = provider.install(spec, env)
        self.assertEqual(state, "installed")
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0][0], "sh")
        self.assertEqual(commands[0][2:], ["-y"])

    def test_homebrew_batches_status_and_normalizes_tap_qualified_names(self) -> None:
        # BrewProvider and CaskProvider issue one batch query and match tap-qualified formula names.
        commands: list[list[str]] = []

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            commands.append(cmd)
            if cmd == ["brew", "list", "--versions"]:
                return _completed(cmd, stdout="ripgrep 14.1.0\nengram 3.7.2\n")
            if cmd == ["brew", "list", "--cask", "--versions"]:
                return _completed(cmd, stdout="ghostty 1.4.0\n")
            return _completed(cmd)

        env = _env("darwin", available_tools={"brew", "sudo"}, runner=fake_runner)
        brew_statuses = BrewProvider().status_many(
            {
                "ripgrep": "ripgrep",
                "engram": "gentleman-programming/tap/engram",
                "missing": "not-installed",
            },
            env,
        )
        self.assertEqual(len(commands), 1)
        self.assertTrue(brew_statuses["ripgrep"].installed)
        self.assertTrue(brew_statuses["engram"].installed)
        self.assertEqual(brew_statuses["engram"].version, "3.7.2")
        self.assertFalse(brew_statuses["missing"].installed)

        cask_statuses = CaskProvider().status_many({"ghostty": "ghostty"}, env)
        self.assertTrue(cask_statuses["ghostty"].installed)

    def test_snap_install_passes_classic_flag_when_configured(self) -> None:
        # SnapProvider adds --classic when requested and delegates privilege elevation to Environment.
        commands: list[list[str]] = []

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            commands.append(cmd)
            if cmd == ["snap", "list"]:
                return _completed(
                    cmd,
                    stdout="Name     Version  Rev  Tracking\nghostty  1.4.0    42   latest/stable\n",
                )
            return _completed(cmd)

        snap = SnapProvider()
        env = _env("linux", available_tools={"snap", "sudo"}, runner=fake_runner)
        state, version = snap.install(SnapSpec(package="ghostty", classic=True), env)
        self.assertEqual((state, version), ("installed", "1.4.0"))
        self.assertEqual(
            commands[0], ["sudo", "snap", "install", "ghostty", "--classic"]
        )

    def test_snap_channel_is_passed_to_install_and_refresh(self) -> None:
        # A configured channel is forwarded to snap install and snap refresh.
        # Refresh always passes --channel so stable can retarget a tracked snap.
        snap = SnapProvider()
        spec = SnapSpec(package="ghostty", channel="latest/edge", classic=True)
        self.assertEqual(
            list(snap.install_argv(spec)),
            ["snap", "install", "ghostty", "--channel", "latest/edge", "--classic"],
        )
        self.assertEqual(
            list(snap.update_argv(spec)),
            ["snap", "refresh", "ghostty", "--channel", "latest/edge"],
        )
        stable = SnapSpec(package="ghostty", channel="stable", classic=True)
        self.assertEqual(
            list(snap.install_argv(stable)),
            ["snap", "install", "ghostty", "--classic"],
        )
        self.assertEqual(
            list(snap.update_argv(stable)),
            ["snap", "refresh", "ghostty", "--channel", "stable"],
        )
        self.assertEqual(
            list(snap.update_argv(SnapSpec(package="ghostty"))),
            ["snap", "refresh", "ghostty", "--channel", "stable"],
        )
        with self.assertRaises(EquipError):
            snap.parse_entry(
                {"package": "ghostty", "channel": "latest/nope"}, "linux.snap"
            )

    def test_native_update_reports_up_to_date_when_version_is_unchanged(self) -> None:
        # NativeProvider.update returns up_to_date when before/after versions match.
        apt = AptProvider()

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            if argv[0] == "dpkg-query":
                return _completed(
                    argv, stdout="ripgrep\tinstall ok installed\t14.1.0-1\n"
                )
            return _completed(argv)

        env = _env(
            "linux",
            available_tools={"apt", "dpkg-query", "sudo"},
            runner=fake_runner,
        )
        state, version = apt.update(
            AptSpec(package="ripgrep"),
            InstallStatus(installed=True, version="14.1.0-1", provider_name="apt"),
            env,
        )
        self.assertEqual((state, version), ("up_to_date", "14.1.0-1"))

    def test_winget_matches_exact_package_id_not_prefix(self) -> None:
        # Winget status must not confuse Foo.Bar with Foo.Bar.Extra and extracts version.
        winget = WingetProvider()
        table_output = (
            "Name            Id                      Version  Source\n"
            "--------------------------------------------------------\n"
            "Other Tool      BurntSushi.ripgrep.GNU  14.0.0   winget\n"
        )
        env_miss = _env(
            "windows",
            available_tools={"winget"},
            runner=lambda argv: _completed(argv, stdout=table_output),
        )
        self.assertFalse(winget.status("BurntSushi.ripgrep", env_miss).installed)

        hit_output = (
            "Name      Id                       Version  Source\n"
            "---------------------------------------------------\n"
            "ripgrep   BurntSushi.ripgrep.MSVC  14.1.1   winget\n"
        )
        env_hit = _env(
            "windows",
            available_tools={"winget"},
            runner=lambda argv: _completed(argv, stdout=hit_output),
        )
        status = winget.status("BurntSushi.ripgrep.MSVC", env_hit)
        self.assertTrue(status.installed)
        self.assertEqual(status.version, "14.1.1")


class RegistrySelectionTests(unittest.TestCase):
    def test_prefers_distro_native_manager_over_snap_when_both_available(self) -> None:
        # When both dnf and snap are available and neither installed, dnf wins.
        registry = default_provider_registry()
        meta = PackageMeta(package_id="ghostty", name="Ghostty")
        specs = registry.parse_platform(
            "linux",
            {"snap": {"package": "ghostty", "classic": True}, "dnf": "ghostty"},
            meta,
            "ghostty.toml",
        )
        pkg = Package(meta=meta, specs_by_os={"linux": specs})
        env = _env(
            "linux",
            available_tools={"dnf", "rpm", "snap"},
            runner=lambda argv: _completed(argv, returncode=1),
        )
        provider, _, status = registry.resolve(pkg, env)
        self.assertEqual(provider.name, "dnf")
        self.assertFalse(status.installed)

    def test_reuses_already_installed_lower_priority_provider(self) -> None:
        # If snap already has the package installed, resolution selects snap to avoid duplicate install.
        registry = default_provider_registry()
        meta = PackageMeta(package_id="ghostty", name="Ghostty")
        specs = registry.parse_platform(
            "linux",
            {"snap": {"package": "ghostty", "classic": True}, "dnf": "ghostty"},
            meta,
            "ghostty.toml",
        )
        pkg = Package(meta=meta, specs_by_os={"linux": specs})

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            if argv == ["snap", "list"]:
                return _completed(
                    argv,
                    stdout="Name     Version  Rev\nghostty  1.4.0    10\n",
                )
            return _completed(argv, returncode=1)

        env = _env("linux", available_tools={"dnf", "rpm", "snap"}, runner=fake_runner)
        provider, _, status = registry.resolve(pkg, env)
        self.assertEqual(provider.name, "snap")
        self.assertTrue(status.installed)
        self.assertEqual(status.version, "1.4.0")

    def test_probe_batch_calls_each_provider_once_across_many_packages(self) -> None:
        # Probing multiple brew packages issues only a single `brew list --versions` subprocess.
        registry = default_provider_registry()
        pkgs = [
            Package(
                meta=PackageMeta(package_id=name, name=name),
                specs_by_os={"darwin": {"brew": name}},
            )
            for name in ("ripgrep", "jq", "yq")
        ]
        calls: list[list[str]] = []

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            calls.append(list(argv))
            return _completed(argv, stdout="ripgrep 14.1.0\njq 1.7.1\n")

        env = _env("darwin", available_tools={"brew"}, runner=fake_runner)
        probed = registry.probe_batch(pkgs, env)
        self.assertEqual(calls, [["brew", "list", "--versions"]])
        self.assertTrue(not isinstance(probed["ripgrep"], EquipError))
        self.assertTrue(not isinstance(probed["yq"], EquipError))

    def test_reports_missing_tools_when_no_provider_is_available(self) -> None:
        # Missing host package manager tools raise an actionable EquipError naming them.
        registry = default_provider_registry()
        meta = PackageMeta(package_id="ripgrep", name="ripgrep")
        specs = registry.parse_platform(
            "windows", {"winget": "BurntSushi.ripgrep.MSVC"}, meta, "ripgrep.toml"
        )
        pkg = Package(meta=meta, specs_by_os={"windows": specs})
        env = _env(
            "windows", available_tools=set(), runner=lambda argv: _completed(argv)
        )
        with self.assertRaises(EquipError) as ctx:
            registry.resolve(pkg, env)
        self.assertIn("winget", str(ctx.exception))
