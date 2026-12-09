"""Homebrew formula and cask providers for macOS with batch probing and tap support."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from equip.observation import InstallStatus
from equip.providers.base import SimpleNativeProvider
from equip.runtime import Environment


def _short_name(spec: str) -> str:
    """Normalize tap-qualified names like 'owner/tap/engram' to 'engram'."""
    return spec.rsplit("/", 1)[-1]


def _parse_brew_versions_table(stdout: str) -> dict[str, str | None]:
    """Parse multi-line `brew list [--cask] --versions` output into name -> version."""
    installed: dict[str, str | None] = {}
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        installed[parts[0]] = parts[-1] if len(parts) > 1 else None
    return installed


class BrewProvider(SimpleNativeProvider):
    """Homebrew formula provider with O(1) batch probing and batch install/upgrade."""

    name = "brew"
    oses = ("darwin",)
    executable = "brew"
    requires_privilege = False
    supports_batch_install = True
    supports_batch_update = True

    def status(self, spec: str, env: Environment) -> InstallStatus:
        return self.status_many({"_": spec}, env)["_"]

    def status_many(
        self,
        specs: Mapping[str, str],
        env: Environment,
    ) -> dict[str, InstallStatus]:
        if not specs:
            return {}
        result = env.run_capture(["brew", "list", "--versions"])
        installed = (
            _parse_brew_versions_table(result.stdout) if result.returncode == 0 else {}
        )
        statuses: dict[str, InstallStatus] = {}
        for pkg_id, spec in specs.items():
            key = _short_name(spec)
            if key in installed:
                statuses[pkg_id] = InstallStatus(
                    installed=True,
                    version=installed[key],
                    provider_name=self.name,
                )
            else:
                statuses[pkg_id] = InstallStatus(
                    installed=False,
                    provider_name=self.name,
                )
        return statuses

    def install_argv(self, spec: str) -> Sequence[str]:
        return ["brew", "install", spec]

    def install_batch_argv(self, specs: Sequence[str]) -> Sequence[str]:
        return ["brew", "install", *specs]

    def update_argv(self, spec: str) -> Sequence[str]:
        return ["brew", "upgrade", spec]

    def update_batch_argv(self, specs: Sequence[str]) -> Sequence[str]:
        return ["brew", "upgrade", *specs]


class CaskProvider(SimpleNativeProvider):
    """Homebrew cask provider with O(1) batch probing and batch install/upgrade."""

    name = "cask"
    oses = ("darwin",)
    executable = "brew"
    requires_privilege = False
    supports_batch_install = True
    supports_batch_update = True

    def status(self, spec: str, env: Environment) -> InstallStatus:
        return self.status_many({"_": spec}, env)["_"]

    def status_many(
        self,
        specs: Mapping[str, str],
        env: Environment,
    ) -> dict[str, InstallStatus]:
        if not specs:
            return {}
        result = env.run_capture(["brew", "list", "--cask", "--versions"])
        installed = (
            _parse_brew_versions_table(result.stdout) if result.returncode == 0 else {}
        )
        statuses: dict[str, InstallStatus] = {}
        for pkg_id, spec in specs.items():
            key = _short_name(spec)
            if key in installed:
                statuses[pkg_id] = InstallStatus(
                    installed=True,
                    version=installed[key],
                    provider_name=self.name,
                )
            else:
                statuses[pkg_id] = InstallStatus(
                    installed=False,
                    provider_name=self.name,
                )
        return statuses

    def install_argv(self, spec: str) -> Sequence[str]:
        return ["brew", "install", "--cask", spec]

    def install_batch_argv(self, specs: Sequence[str]) -> Sequence[str]:
        return ["brew", "install", "--cask", *specs]

    def update_argv(self, spec: str) -> Sequence[str]:
        return ["brew", "upgrade", "--cask", spec]

    def update_batch_argv(self, specs: Sequence[str]) -> Sequence[str]:
        return ["brew", "upgrade", "--cask", *specs]
