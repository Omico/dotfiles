"""Runtime package and manifest records for the catalog."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from equip.catalog.documents import ManifestDocument
from equip.platform import OsName


@dataclass(frozen=True, slots=True)
class PackageMeta:
    """Platform-independent identity and defaults of a package."""

    package_id: str
    name: str
    description: str | None = None
    auto_updates: bool = False


@dataclass(frozen=True, slots=True)
class Package:
    """Package definition with provider specs and optional recommendations per OS."""

    meta: PackageMeta
    specs_by_os: Mapping[OsName, Mapping[str, Any]] = field(default_factory=dict)
    auto_updates_by_os: Mapping[OsName, bool] = field(default_factory=dict)
    recommended_by_os: Mapping[OsName, str] = field(default_factory=dict)

    @property
    def package_id(self) -> str:
        return self.meta.package_id

    @property
    def name(self) -> str:
        return self.meta.name

    def specs_for(self, os_name: OsName) -> Mapping[str, Any]:
        """Return ordered mapping of provider_name -> parsed spec for os_name."""
        return self.specs_by_os.get(os_name, {})

    def auto_updates_for(self, os_name: OsName) -> bool:
        """Return effective auto_updates setting for os_name (per-OS overrides top-level)."""
        if os_name in self.auto_updates_by_os:
            return self.auto_updates_by_os[os_name]
        return self.meta.auto_updates

    def provider_names_for(self, os_name: OsName) -> tuple[str, ...]:
        return tuple(self.specs_for(os_name))

    def supports_os(self, os_name: OsName) -> bool:
        return bool(self.specs_for(os_name))


@dataclass(frozen=True, slots=True)
class ManifestEntry:
    """Package selection declared in a user manifest."""

    package_id: str
    enabled: bool = True
    oses: tuple[OsName, ...] | None = None

    def applies_to(self, os_name: OsName) -> bool:
        if not self.enabled:
            return False
        if self.oses is None:
            return True
        return os_name in self.oses


def manifest_entries_from_document(
    doc: ManifestDocument,
) -> dict[str, ManifestEntry]:
    """Convert a validated ManifestDocument into ManifestEntry records."""
    entries: dict[str, ManifestEntry] = {}
    for package_id, value in doc.packages.items():
        if isinstance(value, bool):
            entries[package_id] = ManifestEntry(package_id=package_id, enabled=value)
        elif value == "latest":
            entries[package_id] = ManifestEntry(package_id=package_id, enabled=True)
        else:
            oses: tuple[OsName, ...] | None = None
            if value.os is not None:
                oses = (value.os,) if isinstance(value.os, str) else tuple(value.os)
            entries[package_id] = ManifestEntry(
                package_id=package_id, enabled=value.enabled, oses=oses
            )
    return entries
