"""Ordered ProviderRegistry handling platform parsing and batch runtime resolution."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from equip.catalog.models import (
    Package,
    PackageMeta,
)
from equip.errors import EquipError
from equip.observation import InstallStatus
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
from equip.providers.winget import WingetProvider
from equip.runtime import Environment, OsName

ProbeResult = tuple[Provider[Any], Any, InstallStatus]


class ProviderRegistry:
    """Maintains priority-ordered providers per OS for parsing and batch runtime probing."""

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
        """Validate a platform table or model and return priority-ordered provider specs."""
        if isinstance(raw_platform, BaseModel):
            # Extract validated fields shallowly so nested Pydantic models are reused without re-validating.
            platform_map: Mapping[str, Any] = {
                (info.alias or field_name): value
                for field_name, info in type(raw_platform).model_fields.items()
                if field_name != "auto_updates"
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
                if provider.name not in pkg_specs:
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
            statuses_by_provider[provider_name] = provider.status_many(spec_map, env)

        # Resolve each package: installed provider wins, else highest-priority available.
        for pkg_id, candidates in candidates_by_pkg.items():
            chosen: ProbeResult | None = None
            for provider, spec in candidates:
                status = statuses_by_provider[provider.name][pkg_id]
                if status.installed:
                    chosen = (provider, spec, status)
                    break
            if chosen is not None:
                results[pkg_id] = chosen
            else:
                primary_provider, primary_spec = candidates[0]
                primary_status = statuses_by_provider[primary_provider.name][pkg_id]
                results[pkg_id] = (primary_provider, primary_spec, primary_status)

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
    """Build the default registry in best-practice priority order per OS."""
    return ProviderRegistry(
        (
            # macOS: direct upstream app installs before Homebrew formula/cask
            DarwinAppProvider(),
            BrewProvider(),
            CaskProvider(),
            # Linux: distribution-native package managers -> direct .deb/.rpm -> Snap -> upstream script
            AptProvider(),
            DnfProvider(),
            DebProvider(),
            RpmProvider(),
            SnapProvider(),
            ScriptProvider(),
            # Windows
            WingetProvider(),
        )
    )
