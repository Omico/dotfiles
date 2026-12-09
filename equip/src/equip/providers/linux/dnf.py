"""DNF package provider for Fedora and RHEL derivatives."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from equip.observation import InstallStatus
from equip.providers.base import BatchAction, NativeProvider
from equip.providers.linux.rpm import (
    ensure_dnf_repo,
    parse_rpm_manager,
    rpm_package_status,
)
from equip.runtime import Environment
from equip.spec.linux import RpmManagerSpec


class DnfProvider(NativeProvider[RpmManagerSpec]):
    name = "dnf"
    oses = ("linux",)
    executable = "dnf"
    probe_executables = ("rpm",)
    requires_privilege = True
    supports_batch_install = True
    supports_batch_update = True

    def parse_entry(self, raw: Any, context: str) -> RpmManagerSpec:
        return parse_rpm_manager(raw, context)

    def status(self, spec: RpmManagerSpec, env: Environment) -> InstallStatus:
        return self.status_many({"_": spec}, env)["_"]

    def status_many(
        self,
        specs: Mapping[str, RpmManagerSpec],
        env: Environment,
    ) -> dict[str, InstallStatus]:
        return rpm_package_status(
            self.name,
            {pkg_id: spec.package for pkg_id, spec in specs.items()},
            env,
        )

    def prepare(
        self,
        specs: Mapping[str, RpmManagerSpec],
        env: Environment,
        *,
        action: BatchAction,
    ) -> None:
        del action
        seen: set[str] = set()
        for spec in specs.values():
            if spec.repo is None or spec.repo.name in seen:
                continue
            seen.add(spec.repo.name)
            ensure_dnf_repo(spec.repo, env)
        if seen:
            env.run_action(
                ["dnf", "makecache", "--refresh"],
                "Refresh DNF metadata",
                privileged=True,
            )

    def install_argv(self, spec: RpmManagerSpec) -> Sequence[str]:
        return ["dnf", "install", "-y", spec.package]

    def install_batch_argv(self, specs: Sequence[RpmManagerSpec]) -> Sequence[str]:
        return ["dnf", "install", "-y", *(spec.package for spec in specs)]

    def update_argv(self, spec: RpmManagerSpec) -> Sequence[str]:
        return ["dnf", "upgrade", "-y", spec.package]

    def update_batch_argv(self, specs: Sequence[RpmManagerSpec]) -> Sequence[str]:
        return ["dnf", "upgrade", "-y", *(spec.package for spec in specs)]
