"""Platform parsing and batch resolution of package providers."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from typing import Any

from pydantic import BaseModel

from equip.catalog.models import (
    Package,
    PackageMeta,
)
from equip.errors import EquipError
from equip.observation import InstallStatus
from equip.ownership import managed_package
from equip.platform import SUPPORTED_OSES
from equip.providers.base import Provider
from equip.providers.darwin.provider import DarwinAppProvider
from equip.providers.homebrew import BrewProvider, CaskProvider
from equip.providers.linux import (
    AptProvider,
    DebProvider,
    DnfProvider,
    RpmProvider,
    ScriptProvider,
    SnapProvider,
)
from equip.providers.linux.distro import read_distro
from equip.providers.winget import WingetProvider
from equip.runtime import Environment, OsName

ProbeResult = tuple[Provider[Any], Any, InstallStatus]

DEBIAN_PROVIDERS = frozenset({"apt", "deb"})
FEDORA_PROVIDERS = frozenset({"dnf", "rpm"})


def fresh_provider(names: AbstractSet[str], recommended: str | None) -> str | None:
    if recommended is not None and recommended in names:
        return recommended
    if len(names) == 1:
        return next(iter(names))
    native = names & {"apt", "dnf"}
    return next(iter(native)) if len(native) == 1 else None


def _installed_provider(
    pkg: Package, installed: dict[str, ProbeResult], env: Environment
) -> ProbeResult:
    if len(installed) == 1:
        return next(iter(installed.values()))
    # Archive and repository installs can refer to the very same database row.
    for manager, archive in (("apt", "deb"), ("dnf", "rpm")):
        if (
            installed.keys() == {manager, archive}
            and installed[manager][1].package == installed[archive][1].package
        ):
            managed = managed_package(env, pkg)
            if managed and archive in managed.specs_for(env.os_name):
                return installed[archive]
            return installed[manager]
    raise EquipError(f"Multiple installations found for '{pkg.package_id}'.")


class ProviderRegistry:
    """Registers providers per OS for parsing and batch runtime probing."""

    def __init__(self, providers: Sequence[Provider[Any]]) -> None:
        self._by_name: dict[str, Provider[Any]] = {
            provider.name: provider for provider in providers
        }
        by_os: dict[OsName, list[Provider[Any]]] = {
            os_name: [] for os_name in SUPPORTED_OSES
        }
        for provider in providers:
            for os_name in provider.oses:
                by_os[os_name].append(provider)
        self._by_os: dict[OsName, tuple[Provider[Any], ...]] = {
            os_name: tuple(items) for os_name, items in by_os.items()
        }

    def get(self, name: str) -> Provider[Any]:
        provider = self._by_name.get(name)
        if provider is None:
            raise EquipError(f"Unknown provider: {name}")
        return provider

    def providers_for(self, os_name: OsName) -> tuple[Provider[Any], ...]:
        return self._by_os[os_name]

    def parse_platform(
        self,
        os_name: OsName,
        raw_platform: Any,
        meta: PackageMeta,
        context: str,
    ) -> dict[str, Any]:
        """Validate a platform table or model and return its provider specs."""
        if isinstance(raw_platform, BaseModel):
            # Extract validated fields shallowly so nested Pydantic models are reused without re-validating.
            platform_map: Mapping[str, Any] = {
                (info.alias or field_name): value
                for field_name, info in type(raw_platform).model_fields.items()
                if field_name not in {"auto_updates", "recommended"}
                and (value := getattr(raw_platform, field_name)) is not None
            }
        elif isinstance(raw_platform, Mapping):
            platform_map = raw_platform
        else:
            raise EquipError(f"{context}: [{os_name}] must be a table.")

        providers = self.providers_for(os_name)
        allowed_keys: set[str] = set()
        for provider in providers:
            allowed_keys.update(provider.handled_keys)

        unknown = set(platform_map) - allowed_keys
        if unknown:
            raise EquipError(
                f"{context}: unknown fields in [{os_name}]: {', '.join(sorted(unknown))}."
            )

        specs: dict[str, Any] = {}
        consumed_keys: set[str] = set()
        for provider in providers:
            spec = provider.parse(platform_map, meta, f"{context} [{os_name}]")
            if spec is not None:
                specs[provider.name] = spec
                consumed_keys.update(provider.handled_keys & set(platform_map))

        unconsumed = set(platform_map) - consumed_keys
        if unconsumed:
            raise EquipError(
                f"{context}: [{os_name}] defines fields without a matching source or backend: "
                f"{', '.join(sorted(unconsumed))}."
            )

        if not specs:
            raise EquipError(
                f"{context}: [{os_name}] must define at least one installation provider."
            )

        return specs

    def probe_batch(
        self,
        packages: Sequence[Package],
        env: Environment,
    ) -> dict[str, ProbeResult | EquipError]:
        """Probe all packages in one batch call per available provider."""
        os_providers = self.providers_for(env.os_name)
        availability: dict[str, bool] = {}
        missing_cache: dict[str, tuple[str, ...]] = {}

        def _is_available(provider: Provider[Any]) -> bool:
            if provider.name not in availability:
                availability[provider.name] = provider.is_available(env)
            return availability[provider.name]

        def _missing_tools(provider: Provider[Any]) -> tuple[str, ...]:
            if provider.name not in missing_cache:
                missing_cache[provider.name] = provider.missing_tools(env)
            return missing_cache[provider.name]

        # Collect candidate available providers for each package and group by provider.
        candidates_by_pkg: dict[str, list[tuple[Provider[Any], Any]]] = {}
        specs_by_provider: dict[str, dict[str, Any]] = {}
        results: dict[str, ProbeResult | EquipError] = {}

        excluded: frozenset[str] = frozenset()
        if (
            env.os_name == "linux"
            and any(
                (DEBIAN_PROVIDERS | FEDORA_PROVIDERS).intersection(
                    pkg.specs_for("linux")
                )
                for pkg in packages
            )
            and all(env.which(tool) for tool in ("apt", "dpkg-query", "dnf", "rpm"))
        ):
            distro = read_distro(env)
            if distro.distro_id in {"ubuntu", "debian"} or distro.ubuntu_codename:
                excluded = FEDORA_PROVIDERS
            elif distro.distro_id == "fedora":
                excluded = DEBIAN_PROVIDERS

        for pkg in packages:
            pkg_specs = pkg.specs_for(env.os_name)
            if not pkg_specs:
                results[pkg.package_id] = EquipError(
                    f"Package '{pkg.package_id}' is not defined for {env.os_name}."
                )
                continue

            available: list[tuple[Provider[Any], Any]] = []
            missing_tools: list[str] = []
            for provider in os_providers:
                if provider.name not in pkg_specs or provider.name in excluded:
                    continue
                if _is_available(provider):
                    spec = pkg_specs[provider.name]
                    available.append((provider, spec))
                    specs_by_provider.setdefault(provider.name, {})[pkg.package_id] = (
                        spec
                    )
                else:
                    missing_tools.extend(_missing_tools(provider))

            if not available:
                if pkg_specs.keys() <= excluded:
                    results[pkg.package_id] = EquipError(
                        f"No applicable package source for '{pkg.package_id}' on this distribution."
                    )
                    continue
                tools_list = ", ".join(dict.fromkeys(missing_tools)) or "none"
                results[pkg.package_id] = EquipError(
                    f"No available backend for '{pkg.package_id}' on {env.os_name} "
                    f"(missing tools: {tools_list})."
                )
                continue

            candidates_by_pkg[pkg.package_id] = available

        # Invoke status_many ONCE per available provider.
        statuses_by_provider: dict[str, dict[str, InstallStatus]] = {}
        for provider_name, spec_map in specs_by_provider.items():
            provider = self._by_name[provider_name]
            try:
                statuses_by_provider[provider_name] = provider.status_many(
                    spec_map, env
                )
            except EquipError as exc:
                for pkg_id in spec_map:
                    results[pkg_id] = exc

        for pkg in packages:
            pkg_id = pkg.package_id
            if pkg_id in results:
                continue
            candidates = {
                provider.name: (
                    provider,
                    spec,
                    statuses_by_provider[provider.name][pkg_id],
                )
                for provider, spec in candidates_by_pkg[pkg_id]
            }
            installed = {
                name: entry for name, entry in candidates.items() if entry[2].installed
            }
            if installed:
                try:
                    results[pkg_id] = _installed_provider(pkg, installed, env)
                except EquipError as exc:
                    results[pkg_id] = exc
                continue
            choice = fresh_provider(
                candidates.keys(), pkg.recommended_by_os.get(env.os_name)
            )
            if choice:
                results[pkg_id] = candidates[choice]
            else:
                results[pkg_id] = EquipError(
                    f"Multiple providers available for '{pkg_id}'. Set recommended in [{env.os_name}]."
                )

        return results

    def resolve(
        self,
        package: Package,
        env: Environment,
    ) -> ProbeResult:
        """Resolve one package to its winning (provider, spec, status)."""
        entry = self.probe_batch([package], env)[package.package_id]
        if isinstance(entry, EquipError):
            raise entry
        return entry


def default_provider_registry() -> ProviderRegistry:
    """Build the registry of built-in providers."""
    return ProviderRegistry(
        (
            DarwinAppProvider(),
            BrewProvider(),
            CaskProvider(),
            AptProvider(),
            DnfProvider(),
            DebProvider(),
            RpmProvider(),
            SnapProvider(),
            ScriptProvider(),
            WingetProvider(),
        )
    )
