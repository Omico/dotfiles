"""Load and validate package definitions and user manifests from TOML."""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from equip.catalog.documents import (
    ManifestDocument,
    PackageDocument,
)
from equip.catalog.models import (
    ManifestEntry,
    Package,
    PackageMeta,
    manifest_entries_from_document,
)
from equip.errors import EquipError
from equip.platform import SUPPORTED_OSES, OsName
from equip.providers.registry import ProviderRegistry, default_provider_registry
from equip.runtime import UserPaths
from equip.spec import PlatformSpec
from equip.spec.common import format_validation_error

PACKAGE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def default_packages_dir(env: Mapping[str, str] | None = None) -> Path:
    """Locate the package definitions directory from env or the equip checkout."""
    environ = os.environ if env is None else env
    override = environ.get("EQUIP_PACKAGES_DIR", "").strip()
    if override:
        return Path(override)
    # equip/src/equip/catalog/loader.py -> equip/packages
    return Path(__file__).resolve().parents[3] / "packages"


def discover_manifest(
    explicit: Path | None,
    *,
    env: Mapping[str, str] | None = None,
    paths: UserPaths | None = None,
) -> Path | None:
    """Find the manifest path from CLI flag, environment, or default locations."""
    if explicit is not None:
        return explicit
    environ = os.environ if env is None else env
    env_manifest = environ.get("EQUIP_MANIFEST", "").strip()
    if env_manifest:
        return Path(env_manifest)
    repo_manifest = Path(__file__).resolve().parents[3] / "equip.toml"
    if repo_manifest.is_file():
        return repo_manifest
    if paths is not None:
        user_manifest = paths.config_dir / "config.toml"
        if user_manifest.is_file():
            return user_manifest
    return None


def load_package(
    path: Path,
    *,
    registry: ProviderRegistry | None = None,
) -> Package:
    """Load and validate a single package definition TOML file."""
    active_registry = registry if registry is not None else default_provider_registry()
    package_id = path.stem
    if not PACKAGE_ID_PATTERN.match(package_id):
        raise EquipError(
            f"Invalid package filename '{path.name}': ID must match [a-z0-9][a-z0-9-]*."
        )
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise EquipError(f"Failed to read package definition '{path}': {exc}") from exc

    try:
        doc = PackageDocument.model_validate(data)
    except ValidationError as exc:
        raise EquipError(format_validation_error(exc, path.name)) from exc

    meta = PackageMeta(
        package_id=package_id,
        name=doc.name,
        description=doc.description,
        auto_updates=doc.auto_updates,
    )

    specs_by_os: dict[OsName, dict[str, Any]] = {}
    auto_updates_by_os: dict[OsName, bool] = {}
    recommended_by_os: dict[OsName, str] = {}
    sections: dict[OsName, PlatformSpec | None] = {
        "darwin": doc.darwin,
        "linux": doc.linux,
        "windows": doc.windows,
    }
    for os_name in SUPPORTED_OSES:
        section = sections[os_name]
        if section is None:
            continue
        if section.recommended is not None:
            recommended_by_os[os_name] = section.recommended
        if section.auto_updates is not None:
            auto_updates_by_os[os_name] = section.auto_updates
            effective_meta = PackageMeta(
                package_id=meta.package_id,
                name=meta.name,
                description=meta.description,
                auto_updates=section.auto_updates,
            )
        else:
            effective_meta = meta

        specs_by_os[os_name] = active_registry.parse_platform(
            os_name, section, effective_meta, path.name
        )

    return Package(
        meta=meta,
        specs_by_os=specs_by_os,
        auto_updates_by_os=auto_updates_by_os,
        recommended_by_os=recommended_by_os,
    )


def load_packages(
    packages_dir: Path,
    *,
    registry: ProviderRegistry | None = None,
) -> dict[str, Package]:
    """Load all package definitions from packages_dir sorted by package ID."""
    if not packages_dir.is_dir():
        raise EquipError(f"Packages directory does not exist: {packages_dir}")
    active_registry = registry if registry is not None else default_provider_registry()
    packages: dict[str, Package] = {}
    for file_path in sorted(packages_dir.glob("*.toml")):
        pkg = load_package(file_path, registry=active_registry)
        packages[pkg.package_id] = pkg
    return packages


def load_manifest(path: Path) -> dict[str, ManifestEntry]:
    """Load a user manifest declaring desired packages under [packages]."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise EquipError(f"Failed to read manifest '{path}': {exc}") from exc

    try:
        doc = ManifestDocument.model_validate(data)
    except ValidationError as exc:
        raise EquipError(format_validation_error(exc, str(path))) from exc

    return manifest_entries_from_document(doc)
