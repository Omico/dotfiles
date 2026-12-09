"""macOS direct application Provider implementation with integration drift self-healing."""

from __future__ import annotations

import hashlib
import plistlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, StrictBool, ValidationError

from equip.catalog.models import PackageMeta
from equip.errors import EquipError
from equip.observation import (
    InstallStatus,
    ProviderActionState,
)
from equip.providers.base import BatchAction, install_individually
from equip.providers.darwin.archives import ARCHIVE_INSTALLERS, ArchiveInstaller
from equip.providers.darwin.integrations import (
    IntegrationSpec,
    install_integrations,
    integrations_need_repair,
    parse_integrations,
)
from equip.providers.darwin.sources import (
    DEFAULT_SOURCE_REGISTRY,
    ArchiveFormat,
    BoundSource,
    ResolvedArtifact,
    SourceRegistry,
)
from equip.runtime import Environment, OsName, UserPaths
from equip.spec.common import (
    NonEmptyStr,
    format_validation_error,
)


class _DarwinAppOptions(BaseModel):
    model_config = ConfigDict(extra="ignore")

    app: NonEmptyStr | None = None
    pkg: NonEmptyStr | None = None
    auto_updates: StrictBool | None = None


@dataclass(frozen=True, slots=True)
class DarwinAppSpec:
    """Validated configuration for a direct macOS application install."""

    app_name: str
    source: BoundSource[Any]
    pkg_name: str | None = None
    auto_updates: bool = False
    integrations: IntegrationSpec = field(default_factory=IntegrationSpec)


def resolve_app_path(spec: DarwinAppSpec, paths: UserPaths) -> Path:
    configured = Path(spec.app_name)
    if configured.is_absolute():
        return configured
    return paths.applications_dir / configured


def read_app_version(app_path: Path) -> str | None:
    """Read CFBundleShortVersionString (or CFBundleVersion) from Info.plist."""
    plist_path = app_path / "Contents" / "Info.plist"
    if not plist_path.is_file():
        return None
    try:
        data = plistlib.loads(plist_path.read_bytes())
    except (OSError, plistlib.InvalidFileException):
        return None
    if not isinstance(data, dict):
        return None
    for key in ("CFBundleShortVersionString", "CFBundleVersion"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


class DarwinAppProvider:
    """Provider that downloads and installs macOS apps directly from upstream sources."""

    name = "darwin-app"
    oses: tuple[OsName, ...] = ("darwin",)
    requires_privilege: bool = False

    def __init__(
        self,
        *,
        sources: SourceRegistry = DEFAULT_SOURCE_REGISTRY,
        installers: Mapping[ArchiveFormat, ArchiveInstaller] = ARCHIVE_INSTALLERS,
    ) -> None:
        self._sources = sources
        self._installers = installers

    @property
    def handled_keys(self) -> frozenset[str]:
        return self._sources.keys | frozenset(
            {
                "app",
                "pkg",
                "auto_updates",
                "cli",
                "manpages",
                "completions",
                "format",
            }
        )

    def parse(
        self,
        raw_platform: Mapping[str, Any],
        meta: PackageMeta,
        context: str,
    ) -> DarwinAppSpec | None:
        bound_source = self._sources.parse(raw_platform, context)
        if "format" in raw_platform and (
            bound_source is None or bound_source.resolver.key != "url"
        ):
            raise EquipError(f"{context}: 'format' requires a url source.")
        if bound_source is None:
            return None

        if any(key in raw_platform for key in ("app", "pkg", "auto_updates")):
            try:
                opts = _DarwinAppOptions.model_validate(raw_platform)
            except ValidationError as exc:
                raise EquipError(format_validation_error(exc, context)) from exc
        else:
            opts = _DarwinAppOptions()

        integrations = parse_integrations(raw_platform, context)
        return DarwinAppSpec(
            app_name=opts.app if opts.app is not None else f"{meta.name}.app",
            source=bound_source,
            pkg_name=opts.pkg,
            auto_updates=(
                opts.auto_updates
                if opts.auto_updates is not None
                else meta.auto_updates
            ),
            integrations=integrations,
        )

    def is_available(self, env: Environment) -> bool:
        return env.os_name == "darwin"

    def missing_tools(self, env: Environment) -> tuple[str, ...]:
        del env
        return ()

    def status(self, spec: DarwinAppSpec, env: Environment) -> InstallStatus:
        app_path = resolve_app_path(spec, env.paths)
        if not app_path.exists():
            return InstallStatus(installed=False, provider_name=self.name)
        return InstallStatus(
            installed=True,
            version=read_app_version(app_path),
            provider_name=self.name,
            needs_repair=integrations_need_repair(
                app_path, spec.integrations, env.paths
            ),
        )

    def status_many(
        self,
        specs: Mapping[str, DarwinAppSpec],
        env: Environment,
    ) -> dict[str, InstallStatus]:
        return {pkg_id: self.status(spec, env) for pkg_id, spec in specs.items()}

    def prepare(
        self,
        specs: Mapping[str, DarwinAppSpec],
        env: Environment,
        *,
        action: BatchAction,
    ) -> None:
        del specs, env, action

    def _ensure_archive(
        self,
        artifact: ResolvedArtifact,
        env: Environment,
        *,
        refresh: bool = False,
    ) -> Path:
        digest = hashlib.sha256(artifact.url.encode("utf-8")).hexdigest()[:16]
        archive_path = env.paths.cache_dir / f"{digest}.{artifact.archive_format}"
        # Mutable unversioned URLs (e.g. /latest) must always re-fetch.
        if refresh or artifact.version is None or not archive_path.is_file():
            env.download_file(artifact.url, archive_path)
        return archive_path

    def _install_artifact(
        self,
        spec: DarwinAppSpec,
        artifact: ResolvedArtifact,
        env: Environment,
        *,
        refresh: bool = False,
    ) -> str | None:
        installer = self._installers.get(artifact.archive_format)
        if installer is None:
            raise EquipError(f"Unsupported archive format: {artifact.archive_format}")
        archive = self._ensure_archive(artifact, env, refresh=refresh)
        app_path = resolve_app_path(spec, env.paths)
        installer.install(archive, app_path, pkg_name=spec.pkg_name, env=env)
        if not app_path.exists():
            raise EquipError(f"Could not verify installation at {app_path}")
        install_integrations(app_path, spec.integrations, env.paths)
        return read_app_version(app_path) or artifact.version

    def install(
        self, spec: DarwinAppSpec, env: Environment
    ) -> tuple[ProviderActionState, str | None]:
        artifact = spec.source.resolve(env)
        version = self._install_artifact(spec, artifact, env)
        return ("installed", version)

    def install_many(
        self,
        specs: Mapping[str, DarwinAppSpec],
        env: Environment,
    ) -> dict[str, tuple[ProviderActionState, str | None]]:
        return install_individually(self, specs, env)

    def repair(
        self,
        spec: DarwinAppSpec,
        current: InstallStatus,
        env: Environment,
    ) -> tuple[ProviderActionState, str | None]:
        app_path = resolve_app_path(spec, env.paths)
        if not app_path.exists():
            raise EquipError(f"Cannot repair missing application bundle: {app_path}")
        install_integrations(app_path, spec.integrations, env.paths)
        return ("repaired", current.version)

    def update(
        self,
        spec: DarwinAppSpec,
        current: InstallStatus,
        env: Environment,
    ) -> tuple[ProviderActionState, str | None]:
        if spec.auto_updates:
            return ("skipped", "auto-updates")
        artifact = spec.source.resolve(env)
        if current.version and artifact.version and current.version == artifact.version:
            return ("up_to_date", current.version)
        version = self._install_artifact(spec, artifact, env, refresh=True)
        return ("updated", version)

    def update_many(
        self,
        specs: Mapping[str, tuple[DarwinAppSpec, InstallStatus]],
        env: Environment,
    ) -> dict[str, tuple[ProviderActionState, str | None]]:
        return {
            pkg_id: self.update(spec, current, env)
            for pkg_id, (spec, current) in specs.items()
        }
