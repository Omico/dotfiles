"""Upstream installer-script provider for Linux (e.g., zed, starship)."""

from __future__ import annotations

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
from equip.spec.linux import ScriptSpec


def _script_present(spec: ScriptSpec, env: Environment) -> bool:
    check = spec.check
    if "/" in check:
        candidate = Path(check)
        path = candidate if candidate.is_absolute() else env.paths.data_dir / candidate
        return path.is_file() or env.which(candidate.name) is not None
    return env.which(check) is not None or (env.paths.bin_dir / check).is_file()


class ScriptProvider(NativeProvider[ScriptSpec]):
    """Lowest-priority Linux fallback that downloads and executes an upstream installer script."""

    name = "script"
    oses = ("linux",)
    executable = "sh"
    requires_privilege = False

    def parse_entry(self, raw: Any, context: str) -> ScriptSpec:
        if isinstance(raw, ScriptSpec):
            return raw
        try:
            return ScriptSpec.model_validate(raw)
        except ValidationError as exc:
            raise EquipError(format_validation_error(exc, context)) from exc

    def status(self, spec: ScriptSpec, env: Environment) -> InstallStatus:
        return InstallStatus(
            installed=_script_present(spec, env), provider_name=self.name
        )

    def prepare(
        self,
        specs: Mapping[str, ScriptSpec],
        env: Environment,
        *,
        action: BatchAction,
    ) -> None:
        del specs, env, action

    def install_argv(self, spec: ScriptSpec) -> Sequence[str]:
        raise NotImplementedError("ScriptProvider runs a downloaded temporary script")

    def update_argv(self, spec: ScriptSpec) -> Sequence[str]:
        raise NotImplementedError("ScriptProvider runs a downloaded temporary script")

    def _run_script(self, spec: ScriptSpec, env: Environment) -> None:
        work = Path(tempfile.mkdtemp(prefix=f"equip-script-{spec.check}-"))
        try:
            script_path = work / "install.sh"
            env.download_file(spec.url, script_path)
            env.run_action(
                [spec.interpreter, str(script_path), *spec.args],
                f"Run installer script for {spec.check}",
                privileged=spec.privileged,
            )
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def install(
        self, spec: ScriptSpec, env: Environment
    ) -> tuple[ProviderActionState, str | None]:
        self._run_script(spec, env)
        return self.status(spec, env).install_result()

    def update(
        self,
        spec: ScriptSpec,
        current: InstallStatus,
        env: Environment,
    ) -> tuple[ProviderActionState, str | None]:
        del current
        self._run_script(spec, env)
        return ("updated", None)
