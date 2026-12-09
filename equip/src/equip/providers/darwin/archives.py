"""macOS archive installers (dmg, zip, pkg) and atomic .app bundle staging."""

from __future__ import annotations

import os
import plistlib
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from equip.errors import EquipError
from equip.runtime import Environment
from equip.spec.darwin import ArchiveFormat


def _extract_mount_point(plist_stdout: str) -> Path:
    try:
        payload = plistlib.loads(plist_stdout.encode("utf-8"))
    except plistlib.InvalidFileException as exc:
        raise EquipError(f"Failed to parse hdiutil attach output: {exc}") from exc
    entities = payload.get("system-entities", []) if isinstance(payload, dict) else []
    for entity in entities:
        if isinstance(entity, dict):
            mount_point = entity.get("mount-point")
            if isinstance(mount_point, str) and mount_point:
                return Path(mount_point)
    raise EquipError("Mounted DMG reported no mount point.")


def _find_bundle(search_root: Path, bundle_name: str) -> Path:
    direct = search_root / bundle_name
    if direct.is_dir():
        return direct
    for candidate in sorted(search_root.rglob("*.app")):
        if candidate.name == bundle_name:
            return candidate
    raise EquipError(f"Could not find '{bundle_name}' inside '{search_root}'.")


def _remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.exists():
        shutil.rmtree(path)


def _quit_app_best_effort(app_path: Path, env: Environment) -> None:
    """Politely ask a running macOS application to quit before bundle replacement."""
    if not app_path.exists() or env.which("osascript") is None:
        return
    app_name = app_path.stem.replace("\\", "\\\\").replace('"', '\\"')
    env.run_capture(
        [
            "osascript",
            "-e",
            f'if application "{app_name}" is running then tell application "{app_name}" to quit',
        ]
    )


def _unhide_app_best_effort(app_path: Path, env: Environment) -> None:
    """Clear macOS Finder hidden flags on newly staged app bundles (e.g. Parallels)."""
    if not app_path.exists():
        return
    if env.which("chflags") is not None:
        env.run_capture(["chflags", "nohidden", str(app_path)])
    if env.which("xattr") is not None:
        env.run_capture(["xattr", "-d", "com.apple.FinderInfo", str(app_path)])


def stage_replace_app(
    source_app: Path,
    destination: Path,
    *,
    copy_bundle: Callable[[Path, Path], None],
) -> None:
    """Replace destination .app using a sibling staging directory and backup rollback."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(
        tempfile.mkdtemp(prefix=f".{destination.name}.stage.", dir=destination.parent)
    )
    staged_app = staging_dir / destination.name
    backup_path = destination.parent / f".{destination.name}.backup.{os.getpid()}"
    moved_existing = False

    try:
        copy_bundle(source_app, staged_app)
        if not staged_app.exists():
            raise EquipError(f"Staged app bundle missing: {staged_app}")

        if destination.exists() or destination.is_symlink():
            if backup_path.exists() or backup_path.is_symlink():
                _remove_path(backup_path)
            os.rename(destination, backup_path)
            moved_existing = True

        os.rename(staged_app, destination)
    except Exception as exc:
        if (
            moved_existing
            and (backup_path.exists() or backup_path.is_symlink())
            and not destination.exists()
            and not destination.is_symlink()
        ):
            try:
                os.rename(backup_path, destination)
            except OSError as restore_exc:
                raise EquipError(
                    f"Install failed ({exc}) and backup restore failed ({restore_exc}); "
                    f"backup retained at {backup_path}"
                ) from exc
        if isinstance(exc, EquipError):
            raise
        raise EquipError(f"Failed to install '{destination.name}': {exc}") from exc
    else:
        if moved_existing and (backup_path.exists() or backup_path.is_symlink()):
            _remove_path(backup_path)
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)


def _ditto_copy(env: Environment) -> Callable[[Path, Path], None]:
    def _copy(src: Path, dst: Path) -> None:
        env.run_checked(["ditto", str(src), str(dst)], "Copy app bundle")

    return _copy


class ArchiveInstaller(Protocol):
    """Contract for installing one macOS archive format."""

    @property
    def archive_format(self) -> ArchiveFormat: ...

    def install(
        self,
        archive: Path,
        app_path: Path,
        *,
        pkg_name: str | None,
        env: Environment,
    ) -> None: ...


class DmgInstaller:
    archive_format: ArchiveFormat = "dmg"

    def install(
        self,
        archive: Path,
        app_path: Path,
        *,
        pkg_name: str | None,
        env: Environment,
    ) -> None:
        plist_out = env.run_checked(
            ["hdiutil", "attach", "-nobrowse", "-readonly", "-plist", str(archive)],
            "Mount DMG",
        )
        mount_point = _extract_mount_point(plist_out)
        try:
            if pkg_name is not None:
                pkg_path = mount_point / pkg_name
                if not pkg_path.exists():
                    raise EquipError(
                        f"Installer package '{pkg_name}' not found in '{mount_point}'."
                    )
                env.run_action(
                    ["installer", "-pkg", str(pkg_path), "-target", "/"],
                    f"Install {pkg_name}",
                    privileged=True,
                )
            else:
                _quit_app_best_effort(app_path, env)
                source_app = _find_bundle(mount_point, app_path.name)
                stage_replace_app(source_app, app_path, copy_bundle=_ditto_copy(env))
                _unhide_app_best_effort(app_path, env)
        finally:
            env.run_capture(["hdiutil", "detach", str(mount_point), "-quiet"])


class ZipInstaller:
    archive_format: ArchiveFormat = "zip"

    def install(
        self,
        archive: Path,
        app_path: Path,
        *,
        pkg_name: str | None,
        env: Environment,
    ) -> None:
        del pkg_name
        extract_dir = Path(tempfile.mkdtemp(prefix="equip-zip-"))
        try:
            env.run_checked(
                ["ditto", "-x", "-k", str(archive), str(extract_dir)],
                "Extract ZIP archive",
            )
            _quit_app_best_effort(app_path, env)
            source_app = _find_bundle(extract_dir, app_path.name)
            stage_replace_app(source_app, app_path, copy_bundle=_ditto_copy(env))
            _unhide_app_best_effort(app_path, env)
        finally:
            shutil.rmtree(extract_dir, ignore_errors=True)


class PkgInstaller:
    archive_format: ArchiveFormat = "pkg"

    def install(
        self,
        archive: Path,
        app_path: Path,
        *,
        pkg_name: str | None,
        env: Environment,
    ) -> None:
        del app_path, pkg_name
        env.run_action(
            ["installer", "-pkg", str(archive), "-target", "/"],
            f"Install {archive.name}",
            privileged=True,
        )


ARCHIVE_INSTALLERS: dict[ArchiveFormat, ArchiveInstaller] = {
    installer.archive_format: installer
    for installer in (DmgInstaller(), ZipInstaller(), PkgInstaller())
}
