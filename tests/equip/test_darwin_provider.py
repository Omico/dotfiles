"""Tests for macOS direct app installation, archive installers, rollback, and integration self-healing."""

from __future__ import annotations

import plistlib
import shutil
import stat
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

from equip.catalog.models import (
    Package,
    PackageMeta,
)
from equip.engine import EquipEngine
from equip.errors import EquipError
from equip.observation import InstallStatus
from equip.providers.darwin.archives import (
    DmgInstaller,
    PkgInstaller,
    stage_replace_app,
)
from equip.providers.darwin.integrations import (
    CliEntry,
    IntegrationSpec,
    install_integrations,
    integrations_need_repair,
)
from equip.providers.darwin.provider import (
    DarwinAppProvider,
    read_app_version,
)
from equip.providers.darwin.sources import ArchiveFormat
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


class DarwinAppTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="equip-darwin-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.paths = UserPaths(
            home=self.root,
            bin_dir=self.root / ".local/bin",
            cache_dir=self.root / ".cache/equip",
            data_dir=self.root / ".local/share",
            config_dir=self.root / ".config/equip",
            applications_dir=self.root / "Applications",
        )
        self.paths.applications_dir.mkdir(parents=True)

    def _create_app(
        self, name: str, version: str, *, parent: Path | None = None
    ) -> Path:
        base = parent or self.paths.applications_dir
        app_path = base / name
        (app_path / "Contents/MacOS").mkdir(parents=True)
        (app_path / "Contents/Resources/man/man1").mkdir(parents=True)
        (app_path / "Contents/Resources/fish/vendor_completions.d").mkdir(parents=True)
        (app_path / "Contents/Resources/zsh/site-functions").mkdir(parents=True)
        (app_path / "Contents/Resources/bash-completion/completions").mkdir(
            parents=True
        )
        (app_path / "Contents/Info.plist").write_bytes(
            plistlib.dumps({"CFBundleShortVersionString": version})
        )
        binary = app_path / "Contents/MacOS/ghostty"
        binary.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
        binary.chmod(0o755)
        (app_path / "Contents/Resources/man/man1/ghostty.1").write_text(
            "man1", encoding="utf-8"
        )
        (
            app_path / "Contents/Resources/fish/vendor_completions.d/ghostty.fish"
        ).write_text("fish", encoding="utf-8")
        (app_path / "Contents/Resources/zsh/site-functions/_ghostty").write_text(
            "zsh", encoding="utf-8"
        )
        (
            app_path / "Contents/Resources/bash-completion/completions/ghostty.bash"
        ).write_text("bash", encoding="utf-8")
        return app_path

    def test_reads_version_from_info_plist(self) -> None:
        # CFBundleShortVersionString is extracted from Contents/Info.plist.
        app_path = self._create_app("Ghostty.app", "1.4.0")
        self.assertEqual(read_app_version(app_path), "1.4.0")

    def test_install_integrations_and_detect_drift(self) -> None:
        # Integrations install cleanly, report no drift, and detect deletion immediately.
        app_path = self._create_app("Ghostty.app", "1.4.0")
        integrations = IntegrationSpec(
            cli=(
                CliEntry(
                    name="ghostty",
                    mode="wrapper",
                    target="Contents/MacOS/ghostty",
                    args=("--flag",),
                ),
                CliEntry(
                    name="ghostty-link",
                    mode="symlink",
                    target="Contents/MacOS/ghostty",
                ),
            ),
            manpages=("Contents/Resources/man/man1/ghostty.1",),
            completions={
                "bash": (
                    "Contents/Resources/bash-completion/completions/ghostty.bash",
                ),
                "fish": ("Contents/Resources/fish/vendor_completions.d/ghostty.fish",),
                "zsh": ("Contents/Resources/zsh/site-functions/_ghostty",),
            },
        )
        self.assertTrue(integrations_need_repair(app_path, integrations, self.paths))
        install_integrations(app_path, integrations, self.paths)
        self.assertFalse(integrations_need_repair(app_path, integrations, self.paths))

        wrapper = self.paths.bin_dir / "ghostty"
        self.assertTrue(wrapper.is_file())
        self.assertTrue(bool(wrapper.stat().st_mode & stat.S_IXUSR))
        self.assertIn("--flag", wrapper.read_text(encoding="utf-8"))

        # Deleting one completion triggers drift detection.
        (self.paths.data_dir / "fish/vendor_completions.d/ghostty.fish").unlink()
        self.assertTrue(integrations_need_repair(app_path, integrations, self.paths))

    def test_sync_repairs_drifted_integrations_without_redownloading(self) -> None:
        # When an .app exists but its CLI wrapper is missing, `sync` repairs it without network access.
        self._create_app("Ghostty.app", "1.4.0")
        provider = DarwinAppProvider()
        spec = provider.parse(
            {
                "url": "https://example.com/Ghostty.dmg",
                "cli": {
                    "ghostty": {
                        "mode": "wrapper",
                        "target": "Contents/MacOS/ghostty",
                    }
                },
            },
            PackageMeta(package_id="ghostty", name="Ghostty"),
            "ghostty.toml [darwin]",
        )
        assert spec is not None
        pkg = Package(
            meta=PackageMeta(package_id="ghostty", name="Ghostty"),
            specs_by_os={"darwin": {"darwin-app": spec}},
        )

        def fail_download(_url: str, _dest: Path) -> None:
            raise AssertionError("repair must not download archive")

        env = Environment(
            os_name="darwin",
            paths=self.paths,
            download_file=fail_download,
        )
        engine = EquipEngine(env)
        outcomes = engine.sync([pkg])
        self.assertEqual(len(outcomes), 1)
        self.assertEqual(outcomes[0].state, "repaired")
        self.assertTrue((self.paths.bin_dir / "ghostty").is_file())

        # Second sync is now a pure no-op.
        second = engine.sync([pkg])
        self.assertEqual(second[0].state, "already_installed")

    def test_stage_replace_app_restores_backup_when_copy_fails(self) -> None:
        # A failed staging copy preserves the existing installed .app bundle intact.
        existing = self._create_app("Ghostty.app", "1.3.0")
        source = self.root / "incoming/Ghostty.app"
        source.mkdir(parents=True)

        def failing_copy(_src: Path, _dst: Path) -> None:
            raise EquipError("simulated ditto failure")

        with self.assertRaises(EquipError):
            stage_replace_app(source, existing, copy_bundle=failing_copy)

        self.assertEqual(read_app_version(existing), "1.3.0")

    def test_stage_replace_app_replaces_existing_symlink_cleanly(self) -> None:
        # Replacing an existing symlinked .app unlinks the backup symlink without calling rmtree.
        real_old = self._create_app("OldTarget.app", "1.0.0", parent=self.root / "real")
        destination = self.paths.applications_dir / "Ghostty.app"
        destination.symlink_to(real_old)

        incoming = self._create_app(
            "Ghostty.app", "2.0.0", parent=self.root / "incoming"
        )

        def copy_tree(src: Path, dst: Path) -> None:
            shutil.copytree(src, dst)

        stage_replace_app(incoming, destination, copy_bundle=copy_tree)
        self.assertFalse(destination.is_symlink())
        self.assertEqual(read_app_version(destination), "2.0.0")
        self.assertTrue(real_old.exists())

    def test_update_skips_auto_updating_apps(self) -> None:
        # Apps with auto_updates = true are skipped on update without touching the network.
        provider = DarwinAppProvider()
        spec = provider.parse(
            {
                "sparkle": "https://example.com/appcast.xml",
                "auto_updates": True,
            },
            PackageMeta(package_id="ghostty", name="Ghostty"),
            "ghostty.toml [darwin]",
        )
        assert spec is not None

        def fail_fetch(_url: str, _headers: object) -> str:
            raise AssertionError("network must not be called for auto-updating app")

        env = Environment(os_name="darwin", paths=self.paths, fetch_text=fail_fetch)
        state, detail = provider.update(
            spec,
            InstallStatus(installed=True, version="1.4.0", provider_name="darwin-app"),
            env,
        )
        self.assertEqual((state, detail), ("skipped", "auto-updates"))

    def test_direct_url_format_comes_from_the_darwin_section(self) -> None:
        # Extensionless downloads read format from the darwin section, not from inside url.
        provider = DarwinAppProvider()
        spec = provider.parse(
            {
                "url": "https://download.mozilla.org/?product=firefox-latest-ssl&os=osx",
                "format": "dmg",
            },
            PackageMeta(package_id="firefox", name="Firefox"),
            "firefox.toml [darwin]",
        )
        assert spec is not None
        artifact = spec.source.resolve(Environment(os_name="darwin", paths=self.paths))
        self.assertEqual(artifact.archive_format, "dmg")

        with self.assertRaises(EquipError):
            provider.parse(
                {"sparkle": "https://example.com/appcast.xml", "format": "dmg"},
                PackageMeta(package_id="ghostty", name="Ghostty"),
                "ghostty.toml [darwin]",
            )

    def test_update_refreshes_mutable_direct_url_instead_of_reusing_stale_cache(
        self,
    ) -> None:
        # Unversioned direct URLs must re-download on update rather than reusing a cached file.
        downloads: list[str] = []

        class FakeInstaller:
            archive_format: ArchiveFormat = "dmg"

            def install(
                self,
                archive: Path,
                app_path: Path,
                *,
                pkg_name: str | None,
                env: Environment,
            ) -> None:
                del pkg_name, env
                version = archive.read_text(encoding="utf-8")
                if app_path.exists():
                    shutil.rmtree(app_path)
                (app_path / "Contents").mkdir(parents=True)
                (app_path / "Contents/Info.plist").write_bytes(
                    plistlib.dumps({"CFBundleShortVersionString": version})
                )

        provider = DarwinAppProvider(installers={"dmg": FakeInstaller()})
        spec = provider.parse(
            {"url": "https://example.com/latest/Demo.dmg"},
            PackageMeta(package_id="demo", name="Demo"),
            "demo.toml [darwin]",
        )
        assert spec is not None

        versions = iter(["1.0.0", "1.1.0"])

        def fake_download(url: str, dest: Path) -> None:
            downloads.append(url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(next(versions), encoding="utf-8")

        env = Environment(
            os_name="darwin",
            paths=self.paths,
            download_file=fake_download,
        )
        install_state, install_ver = provider.install(spec, env)
        self.assertEqual((install_state, install_ver), ("installed", "1.0.0"))

        update_state, update_ver = provider.update(
            spec,
            InstallStatus(installed=True, version="1.0.0", provider_name="darwin-app"),
            env,
        )
        self.assertEqual((update_state, update_ver), ("updated", "1.1.0"))
        self.assertEqual(len(downloads), 2)

    def test_pkg_installer_elevates_installer_command_via_environment(self) -> None:
        # PkgInstaller delegates privilege elevation to Environment rather than hardcoding sudo.
        commands: list[list[str]] = []
        archive = self.root / "Demo.pkg"
        archive.write_bytes(b"pkg")

        env = Environment(
            os_name="darwin",
            paths=self.paths,
            runner=lambda argv: (commands.append(list(argv)), _completed(argv))[1],
            which=lambda name: f"/usr/bin/{name}" if name == "doas" else None,
        )
        PkgInstaller().install(
            archive,
            self.paths.applications_dir / "Demo.app",
            pkg_name=None,
            env=env,
        )
        self.assertEqual(
            commands,
            [["doas", "installer", "-pkg", str(archive), "-target", "/"]],
        )

    def test_dmg_installer_mounts_copies_unhides_and_always_detaches(self) -> None:
        # DmgInstaller mounts via hdiutil, copies bundle with ditto, clears hidden flags, and detaches.
        mount_dir = self.root / "mnt"
        self._create_app("Ghostty.app", "1.4.0", parent=mount_dir)
        plist_output = plistlib.dumps(
            {"system-entities": [{"mount-point": str(mount_dir)}]}
        ).decode("utf-8")

        commands: list[list[str]] = []

        def fake_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
            cmd = list(argv)
            commands.append(cmd)
            if cmd[:2] == ["hdiutil", "attach"]:
                return _completed(cmd, stdout=plist_output)
            if cmd[0] == "ditto":
                shutil.copytree(cmd[1], cmd[2])
                return _completed(cmd)
            return _completed(cmd)

        env = Environment(
            os_name="darwin",
            paths=self.paths,
            runner=fake_runner,
            which=lambda name: (
                f"/usr/bin/{name}" if name in {"chflags", "xattr"} else None
            ),
        )
        app_path = self.paths.applications_dir / "Ghostty.app"
        DmgInstaller().install(
            self.root / "Ghostty.dmg",
            app_path,
            pkg_name=None,
            env=env,
        )
        self.assertEqual(read_app_version(app_path), "1.4.0")
        self.assertIn(["chflags", "nohidden", str(app_path)], commands)
        self.assertIn(["hdiutil", "detach", str(mount_dir), "-quiet"], commands)
