"""Direct .deb package provider for Debian and Ubuntu."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from equip.errors import EquipError
from equip.observation import (
    InstallStatus,
    ProviderActionState,
)
from equip.providers.base import BatchAction, NativeProvider
from equip.runtime import Environment
from equip.spec.common import format_validation_error
from equip.spec.linux import DebSpec


class DebProvider(NativeProvider[DebSpec]):
    """Downloads a direct .deb artifact and installs it through apt."""

    name = "deb"
    oses = ("linux",)
    executable = "apt"
    probe_executables = ("dpkg-query",)
    requires_privilege = True

    def parse_entry(self, raw: Any, context: str) -> DebSpec:
        if isinstance(raw, DebSpec):
            return raw
        try:
            return DebSpec.model_validate(raw)
        except ValidationError as exc:
            raise EquipError(format_validation_error(exc, context)) from exc

    def status(self, spec: DebSpec, env: Environment) -> InstallStatus:
        output = env.run_checked(
            ["dpkg-query", "-W", "-f=${Status}\t${Version}\n", spec.package],
            "Query dpkg",
            accepted=(0, 1),
        )
        if "\t" in output:
            state, version = output.strip().split("\t", 1)
            if "install ok installed" in state:
                return InstallStatus(
                    installed=True,
                    version=version.strip() or None,
                    provider_name=self.name,
                )
        return InstallStatus(installed=False, provider_name=self.name)

    def prepare(
        self,
        specs: Mapping[str, DebSpec],
        env: Environment,
        *,
        action: BatchAction,
    ) -> None:
        del specs, env, action

    def install_argv(self, spec: DebSpec) -> Sequence[str]:
        raise NotImplementedError("DebProvider installs downloaded local .deb files")

    def update_argv(self, spec: DebSpec) -> Sequence[str]:
        raise NotImplementedError("DebProvider updates via downloaded local .deb files")

    def _download_and_install(self, spec: DebSpec, env: Environment) -> InstallStatus:
        url = spec.resolve_url(env.arch)
        work = Path(tempfile.mkdtemp(prefix=f"equip-deb-{spec.package}-"))
        try:
            # Ensure APT's unprivileged _apt sandbox user can traverse and read the .deb.
            os.chmod(work, 0o755)
            deb_path = work / f"{spec.package}.deb"
            env.download_file(url, deb_path)
            os.chmod(deb_path, 0o644)
            env.run_action(
                ["apt", "install", "-y", str(deb_path)],
                f"Install {spec.package} (.deb)",
                privileged=True,
            )
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return self.status(spec, env)

    def install(
        self, spec: DebSpec, env: Environment
    ) -> tuple[ProviderActionState, str | None]:
        after = self._download_and_install(spec, env)
        return after.install_result()

    def update(
        self,
        spec: DebSpec,
        current: InstallStatus,
        env: Environment,
    ) -> tuple[ProviderActionState, str | None]:
        after = self._download_and_install(spec, env)
        if current.version and after.version and current.version == after.version:
            return ("up_to_date", after.version)
        return ("updated", after.version)
