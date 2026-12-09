"""Universal batch-capable Provider protocol and NativeProvider template base."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from typing import Any, Generic, Literal, Protocol, TypeVar

from pydantic import ValidationError

from equip.catalog.models import PackageMeta
from equip.errors import EquipError
from equip.observation import (
    InstallStatus,
    ProviderActionState,
)
from equip.runtime import Environment, OsName
from equip.spec.common import (
    NativeSpec,
    format_validation_error,
)

SpecT = TypeVar("SpecT")
BatchAction = Literal["install", "update"]


class Provider(Protocol[SpecT]):
    """Single contract implemented by every package installation provider."""

    @property
    def name(self) -> str: ...

    @property
    def oses(self) -> tuple[OsName, ...]: ...

    @property
    def handled_keys(self) -> frozenset[str]: ...

    @property
    def requires_privilege(self) -> bool: ...

    def parse(
        self,
        raw_platform: Mapping[str, Any],
        meta: PackageMeta,
        context: str,
    ) -> SpecT | None:
        """Parse provider-owned fields from a platform table, or return None if absent."""
        ...

    def is_available(self, env: Environment) -> bool:
        """Return True when this provider can run on the current host."""
        ...

    def missing_tools(self, env: Environment) -> tuple[str, ...]:
        """Return required executables currently absent on env."""
        ...

    def status(self, spec: SpecT, env: Environment) -> InstallStatus:
        """Check whether one package is installed through this provider."""
        ...

    def status_many(
        self,
        specs: Mapping[str, SpecT],
        env: Environment,
    ) -> dict[str, InstallStatus]:
        """Probe installation state for multiple packages in one pass."""
        ...

    def prepare(
        self,
        specs: Mapping[str, SpecT],
        env: Environment,
        *,
        action: BatchAction,
    ) -> None:
        """Run one-time provider setup (e.g. repo setup / index refresh) before mutations."""
        ...

    def install(
        self, spec: SpecT, env: Environment
    ) -> tuple[ProviderActionState, str | None]:
        """Install one package and return (state, detail)."""
        ...

    def install_many(
        self,
        specs: Mapping[str, SpecT],
        env: Environment,
    ) -> dict[str, tuple[ProviderActionState, str | None]]:
        """Install multiple packages, optionally batching into one native command."""
        ...

    def repair(
        self,
        spec: SpecT,
        current: InstallStatus,
        env: Environment,
    ) -> tuple[ProviderActionState, str | None]:
        """Repair integration drift for an already-installed package."""
        ...

    def update(
        self,
        spec: SpecT,
        current: InstallStatus,
        env: Environment,
    ) -> tuple[ProviderActionState, str | None]:
        """Update one already-installed package and return (state, detail)."""
        ...

    def update_many(
        self,
        specs: Mapping[str, tuple[SpecT, InstallStatus]],
        env: Environment,
    ) -> dict[str, tuple[ProviderActionState, str | None]]:
        """Update multiple already-installed packages."""
        ...


def install_individually(
    provider: Provider[SpecT], specs: Mapping[str, SpecT], env: Environment
) -> dict[str, tuple[ProviderActionState, str | None]]:
    results: dict[str, tuple[ProviderActionState, str | None]] = {}
    for pkg_id, spec in specs.items():
        try:
            results[pkg_id] = provider.install(spec, env)
        except (EquipError, OSError) as exc:
            results[pkg_id] = ("failed", str(exc))
    return results


class NativeProvider(ABC, Generic[SpecT]):
    """Template base class for CLI-driven native package managers."""

    name: str
    oses: tuple[OsName, ...]
    executable: str
    probe_executables: tuple[str, ...] = ()
    requires_privilege: bool = False
    supports_batch_install: bool = False
    supports_batch_update: bool = False

    @property
    def handled_keys(self) -> frozenset[str]:
        return frozenset({self.name})

    def _required_executables(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys((self.executable, *self.probe_executables)))

    def missing_tools(self, env: Environment) -> tuple[str, ...]:
        return tuple(
            tool for tool in self._required_executables() if env.which(tool) is None
        )

    def is_available(self, env: Environment) -> bool:
        return not self.missing_tools(env)

    def parse(
        self,
        raw_platform: Mapping[str, Any],
        meta: PackageMeta,
        context: str,
    ) -> SpecT | None:
        del meta
        if self.name not in raw_platform:
            return None
        return self.parse_entry(raw_platform[self.name], f"{context}.{self.name}")

    @abstractmethod
    def parse_entry(self, raw: Any, context: str) -> SpecT:
        """Validate and parse the TOML value assigned to this provider key."""

    @abstractmethod
    def status(self, spec: SpecT, env: Environment) -> InstallStatus:
        """Query the native package manager for installation status and version."""

    def status_many(
        self,
        specs: Mapping[str, SpecT],
        env: Environment,
    ) -> dict[str, InstallStatus]:
        return {pkg_id: self.status(spec, env) for pkg_id, spec in specs.items()}

    def prepare(
        self,
        specs: Mapping[str, SpecT],
        env: Environment,
        *,
        action: BatchAction,
    ) -> None:
        del specs, env, action

    @abstractmethod
    def install_argv(self, spec: SpecT) -> Sequence[str]:
        """Return the unprivileged command line to install one spec."""

    def install_batch_argv(self, specs: Sequence[SpecT]) -> Sequence[str]:
        """Return the unprivileged command line to install multiple specs at once."""
        if len(specs) == 1:
            return self.install_argv(specs[0])
        raise NotImplementedError(f"{self.name} does not implement batch install")

    @abstractmethod
    def update_argv(self, spec: SpecT) -> Sequence[str]:
        """Return the unprivileged command line to update one spec."""

    def update_batch_argv(self, specs: Sequence[SpecT]) -> Sequence[str]:
        """Return the unprivileged command line to update multiple specs at once."""
        if len(specs) == 1:
            return self.update_argv(specs[0])
        raise NotImplementedError(f"{self.name} does not implement batch update")

    def install(
        self, spec: SpecT, env: Environment
    ) -> tuple[ProviderActionState, str | None]:
        env.run_action(
            self.install_argv(spec),
            f"Install via {self.name}",
            privileged=self.requires_privilege,
        )
        after = self.status(spec, env)
        return after.install_result()

    def install_many(
        self,
        specs: Mapping[str, SpecT],
        env: Environment,
    ) -> dict[str, tuple[ProviderActionState, str | None]]:
        if not specs:
            return {}
        if self.supports_batch_install and len(specs) > 1:
            failure = None
            try:
                env.run_action(
                    self.install_batch_argv(list(specs.values())),
                    f"Install via {self.name}",
                    privileged=self.requires_privilege,
                )
            except EquipError as exc:
                # A batch can fail after installing some of its missing targets.
                failure = str(exc)
            after_map = self.status_many(specs, env)
            return {
                pkg_id: ("failed", failure)
                if failure and not status.installed
                else status.install_result()
                for pkg_id, status in after_map.items()
            }
        return install_individually(self, specs, env)

    def repair(
        self,
        spec: SpecT,
        current: InstallStatus,
        env: Environment,
    ) -> tuple[ProviderActionState, str | None]:
        del spec, env
        return ("repaired", current.version)

    def update(
        self,
        spec: SpecT,
        current: InstallStatus,
        env: Environment,
    ) -> tuple[ProviderActionState, str | None]:
        env.run_action(
            self.update_argv(spec),
            f"Update via {self.name}",
            privileged=self.requires_privilege,
        )
        after = self.status(spec, env)
        if current.version and after.version and current.version == after.version:
            return ("up_to_date", after.version)
        return ("updated", after.version)

    def update_many(
        self,
        specs: Mapping[str, tuple[SpecT, InstallStatus]],
        env: Environment,
    ) -> dict[str, tuple[ProviderActionState, str | None]]:
        if not specs:
            return {}
        if self.supports_batch_update and len(specs) > 1:
            raw_specs = {pkg_id: spec for pkg_id, (spec, _) in specs.items()}
            env.run_action(
                self.update_batch_argv(list(raw_specs.values())),
                f"Update via {self.name}",
                privileged=self.requires_privilege,
            )
            after_map = self.status_many(raw_specs, env)
            results: dict[str, tuple[ProviderActionState, str | None]] = {}
            for pkg_id, (_, before) in specs.items():
                after = after_map[pkg_id]
                if before.version and after.version and before.version == after.version:
                    results[pkg_id] = ("up_to_date", after.version)
                else:
                    results[pkg_id] = ("updated", after.version)
            return results
        return {
            pkg_id: self.update(spec, current, env)
            for pkg_id, (spec, current) in specs.items()
        }


class SimpleNativeProvider(NativeProvider[str]):
    """Native provider whose TOML entry is a package name string or { package = ... }."""

    def parse_entry(self, raw: Any, context: str) -> str:
        if isinstance(raw, NativeSpec):
            return raw.package
        payload = {"package": raw} if isinstance(raw, str) else raw
        try:
            return NativeSpec.model_validate(payload).package
        except ValidationError as exc:
            raise EquipError(format_validation_error(exc, context)) from exc
