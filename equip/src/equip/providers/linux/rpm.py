"""RPM status probes and direct .rpm installs."""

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
from equip.providers.linux.distro import concrete_repo_url
from equip.runtime import Environment
from equip.spec.common import format_validation_error
from equip.spec.linux import (
    RpmManagerSpec,
    RpmRepoSpec,
    RpmSpec,
)


def parse_rpm_manager(raw: Any, context: str) -> RpmManagerSpec:
    if isinstance(raw, RpmManagerSpec):
        return raw
    payload = {"package": raw} if isinstance(raw, str) else raw
    try:
        return RpmManagerSpec.model_validate(payload)
    except ValidationError as exc:
        raise EquipError(format_validation_error(exc, context)) from exc


def render_dnf_repo(repo: RpmRepoSpec) -> str:
    """Render a dnf .repo file."""
    lines = [
        f"[{repo.name}]",
        f"name={repo.resolved_title()}",
        f"baseurl={repo.baseurl}",
        "enabled=1",
        f"gpgcheck={1 if repo.gpgcheck else 0}",
        f"repo_gpgcheck={1 if repo.repo_gpgcheck else 0}",
        f"gpgkey={repo.gpgkey}",
        f"priority={repo.priority}",
    ]
    return "\n".join(lines) + "\n"


def _write_root_file(env: Environment, dest: Path, content: str, label: str) -> None:
    work = Path(tempfile.mkdtemp(prefix="equip-rpm-repo-"))
    try:
        temporary = work / dest.name
        temporary.write_text(content, encoding="utf-8")
        env.run_action(
            ["install", "-d", "-m", "0755", str(dest.parent)],
            f"Create directory for {label}",
            privileged=True,
        )
        env.run_action(
            ["install", "-m", "0644", str(temporary), str(dest)],
            f"Install {label}",
            privileged=True,
        )
    finally:
        shutil.rmtree(work, ignore_errors=True)


def import_rpm_key(env: Environment, repo: RpmRepoSpec) -> None:
    env.run_action(
        ["rpm", "--import", repo.gpgkey],
        f"Import RPM key for {repo.name}",
        privileged=True,
    )


def ensure_dnf_repo(repo: RpmRepoSpec, env: Environment) -> None:
    concrete_repo_url(repo.baseurl)
    concrete_repo_url(repo.gpgkey)
    dest = Path("/etc/yum.repos.d") / f"{repo.name}.repo"
    expected = render_dnf_repo(repo)
    current = (
        dest.read_text(encoding="utf-8", errors="replace") if dest.is_file() else ""
    )
    if current != expected:
        _write_root_file(env, dest, expected, f"DNF repo {repo.name}")
    import_rpm_key(env, repo)


def _installed_rpm_versions(
    env: Environment, package_names: Sequence[str]
) -> dict[str, str | None]:
    result = env.run_capture(
        ["rpm", "-q", "--qf", "%{NAME}\t%{VERSION}\n", *package_names]
    )
    # rpm -q can return the number of unmatched names in a batch.
    if result.returncode and (
        result.stderr.strip() or not 0 < result.returncode <= len(package_names)
    ):
        raise EquipError(
            f"Query rpm failed (exit {result.returncode}): {result.stderr.strip()}"
        )
    installed: dict[str, str | None] = {}
    for line in result.stdout.splitlines():
        if "\t" not in line:
            continue
        name, version = line.split("\t", 1)
        installed[name.strip()] = version.strip() or None
    return installed


def rpm_package_status(
    provider_name: str,
    packages: Mapping[str, str],
    env: Environment,
) -> dict[str, InstallStatus]:
    if not packages:
        return {}
    installed = _installed_rpm_versions(env, list(dict.fromkeys(packages.values())))
    return {
        pkg_id: (
            InstallStatus(
                installed=True,
                version=installed[package_name],
                provider_name=provider_name,
            )
            if package_name in installed
            else InstallStatus(installed=False, provider_name=provider_name)
        )
        for pkg_id, package_name in packages.items()
    }


class RpmProvider(NativeProvider[RpmSpec]):
    """Downloads a direct .rpm artifact and installs it through dnf."""

    name = "rpm"
    oses = ("linux",)
    executable = "dnf"
    probe_executables = ("rpm",)
    requires_privilege = True

    def parse_entry(self, raw: Any, context: str) -> RpmSpec:
        if isinstance(raw, RpmSpec):
            return raw
        try:
            return RpmSpec.model_validate(raw)
        except ValidationError as exc:
            raise EquipError(format_validation_error(exc, context)) from exc

    def status(self, spec: RpmSpec, env: Environment) -> InstallStatus:
        return self.status_many({"_": spec}, env)["_"]

    def status_many(
        self,
        specs: Mapping[str, RpmSpec],
        env: Environment,
    ) -> dict[str, InstallStatus]:
        return rpm_package_status(
            self.name,
            {pkg_id: spec.package for pkg_id, spec in specs.items()},
            env,
        )

    def prepare(
        self,
        specs: Mapping[str, RpmSpec],
        env: Environment,
        *,
        action: BatchAction,
    ) -> None:
        del specs, env, action

    def install_argv(self, spec: RpmSpec) -> Sequence[str]:
        raise NotImplementedError("RpmProvider installs downloaded local .rpm files")

    def update_argv(self, spec: RpmSpec) -> Sequence[str]:
        raise NotImplementedError("RpmProvider updates via downloaded local .rpm files")

    def _download_and_install(self, spec: RpmSpec, env: Environment) -> InstallStatus:
        url = spec.resolve_url(env.arch)
        work = Path(tempfile.mkdtemp(prefix=f"equip-rpm-{spec.package}-"))
        try:
            rpm_path = work / f"{spec.package}.rpm"
            env.download_file(url, rpm_path)
            env.run_action(
                ["dnf", "install", "-y", str(rpm_path)],
                f"Install {spec.package} (.rpm)",
                privileged=True,
            )
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return self.status(spec, env)

    def install(
        self, spec: RpmSpec, env: Environment
    ) -> tuple[ProviderActionState, str | None]:
        after = self._download_and_install(spec, env)
        return after.install_result()

    def update(
        self,
        spec: RpmSpec,
        current: InstallStatus,
        env: Environment,
    ) -> tuple[ProviderActionState, str | None]:
        after = self._download_and_install(spec, env)
        if current.version and after.version and current.version == after.version:
            return ("up_to_date", after.version)
        return ("updated", after.version)
