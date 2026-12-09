"""Snap package provider for cross-distribution Linux installs."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from equip.errors import EquipError
from equip.observation import InstallStatus
from equip.providers.base import NativeProvider
from equip.runtime import Environment
from equip.spec.common import format_validation_error
from equip.spec.linux import SnapSpec


def _parse_snap_table(stdout: str) -> dict[str, str | None]:
    lines = [line for line in stdout.splitlines() if line.strip()]
    installed: dict[str, str | None] = {}
    for line in lines[1:]:
        cols = line.split()
        if cols:
            installed[cols[0]] = cols[1] if len(cols) > 1 else None
    return installed


class SnapProvider(NativeProvider[SnapSpec]):
    name = "snap"
    oses = ("linux",)
    executable = "snap"
    requires_privilege = True

    def parse_entry(self, raw: Any, context: str) -> SnapSpec:
        if isinstance(raw, SnapSpec):
            return raw
        payload = {"package": raw} if isinstance(raw, str) else raw
        try:
            return SnapSpec.model_validate(payload)
        except ValidationError as exc:
            raise EquipError(format_validation_error(exc, context)) from exc

    def status(self, spec: SnapSpec, env: Environment) -> InstallStatus:
        return self.status_many({"_": spec}, env)["_"]

    def status_many(
        self,
        specs: Mapping[str, SnapSpec],
        env: Environment,
    ) -> dict[str, InstallStatus]:
        if not specs:
            return {}
        result = env.run_capture(["snap", "list"])
        installed = _parse_snap_table(result.stdout) if result.returncode == 0 else {}
        return {
            pkg_id: (
                InstallStatus(
                    installed=True,
                    version=installed[spec.package],
                    provider_name=self.name,
                )
                if spec.package in installed
                else InstallStatus(installed=False, provider_name=self.name)
            )
            for pkg_id, spec in specs.items()
        }

    def install_argv(self, spec: SnapSpec) -> Sequence[str]:
        argv = ["snap", "install", spec.package]
        if spec.channel != "stable":
            argv.extend(("--channel", spec.channel))
        if spec.classic:
            argv.append("--classic")
        return argv

    def update_argv(self, spec: SnapSpec) -> Sequence[str]:
        # Refresh without --channel keeps the channel already being tracked.
        return ["snap", "refresh", spec.package, "--channel", spec.channel]
