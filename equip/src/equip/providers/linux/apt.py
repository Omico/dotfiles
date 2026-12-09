"""APT package provider for Debian/Ubuntu with batching, index refresh, and third-party repos."""

from __future__ import annotations

import json
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from equip.errors import EquipError
from equip.observation import InstallStatus
from equip.providers.base import BatchAction, NativeProvider
from equip.providers.linux.distro import Distro, concrete_repo_url, read_distro
from equip.runtime import Environment
from equip.spec.common import format_validation_error
from equip.spec.linux import (
    AptRepoSpec,
    AptSpec,
)


def _compact_fingerprint(fingerprint: str) -> str:
    return "".join(fingerprint.split()).upper()


def _ppa_key_url(fingerprint: str) -> str:
    compact = _compact_fingerprint(fingerprint)
    return "https://keyserver.ubuntu.com/pks/lookup?op=get&search=0x" + compact


def _launchpad_fingerprint(env: Environment, repo: AptRepoSpec) -> str:
    try:
        payload = json.loads(env.fetch_text(repo.ppa_launchpad_url(), {}))
    except json.JSONDecodeError as exc:
        raise EquipError(f"Launchpad returned invalid JSON for {repo.ppa}.") from exc
    fingerprint = (
        payload.get("signing_key_fingerprint") if isinstance(payload, dict) else None
    )
    if not isinstance(fingerprint, str) or not fingerprint.strip():
        raise EquipError(f"Launchpad PPA {repo.ppa} has no signing key fingerprint.")
    return _compact_fingerprint(fingerprint)


def _components(repo: AptRepoSpec, suites: tuple[str, ...]) -> tuple[str, ...]:
    path_suite = any(suite.endswith("/") for suite in suites)
    if path_suite and "components" not in repo.model_fields_set:
        return ()
    return repo.resolved_components()


def _deb822_source(
    repo: AptRepoSpec, distro: Distro | None
) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """DEB822 URI, suites, and components."""
    if repo.ppa is not None:
        if distro is None or not distro.ubuntu_codename:
            raise EquipError("A PPA needs UBUNTU_CODENAME from /etc/os-release.")
        return repo.ppa_archive_uri(), (distro.ubuntu_codename,), ("main",)
    if repo.uri is None:
        raise EquipError("APT repository has no URI.")
    uri = concrete_repo_url(repo.uri)
    if repo.suites is None:
        codename = distro.release_codename() if distro is not None else ""
        if not codename:
            raise EquipError(
                "APT repository suites were omitted and "
                "/etc/os-release has no release codename."
            )
        suites = (codename,)
    else:
        suites = repo.resolved_suites()
    return uri, suites, _components(repo, suites)


def _signing_key(repo: AptRepoSpec, env: Environment) -> tuple[str, str | None]:
    if repo.ppa is not None:
        fingerprint = repo.fingerprint or _launchpad_fingerprint(env, repo)
        return _ppa_key_url(fingerprint), fingerprint
    if repo.key is None:
        raise EquipError("APT repository has no signing key.")
    return concrete_repo_url(repo.key), repo.fingerprint


def _deb_arch_for(env: Environment) -> str:
    result = env.run_capture(["dpkg", "--print-architecture"])
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    return "arm64" if env.arch == "arm64" else "amd64"


def _render_preferences(repo: AptRepoSpec) -> str:
    blocks = [
        f"Package: {pin.package}\nPin: {pin.pin}\nPin-Priority: {pin.priority}\n"
        for pin in repo.resolved_pins()
    ]
    return "\n".join(blocks)


def _assert_fingerprint(env: Environment, asc_path: Path, expected: str) -> None:
    stdout = env.run_checked(
        ["gpg", "--show-keys", "--with-colons", str(asc_path)],
        f"Read APT key fingerprint for {asc_path.name}",
    )
    found = ""
    for line in stdout.splitlines():
        if not line.startswith("fpr:"):
            continue
        parts = line.split(":")
        if len(parts) > 9 and parts[9]:
            found = parts[9]
            break
    expected_normalized = _compact_fingerprint(expected)
    if found.upper() != expected_normalized:
        actual = found or "missing"
        raise EquipError(
            f"APT key fingerprint {actual} does not match {expected_normalized}."
        )


def _render_deb822(
    uri: str,
    suites: tuple[str, ...],
    components: tuple[str, ...],
    keyring_path: Path,
    deb_arch: str,
) -> str:
    lines = [
        "Types: deb",
        f"URIs: {uri}",
        f"Suites: {' '.join(suites)}",
    ]
    if components:
        lines.append(f"Components: {' '.join(components)}")
    lines.append(f"Architectures: {deb_arch}")
    lines.append(f"Signed-By: {keyring_path}")
    return "\n".join(lines) + "\n"


def _ensure_repo(repo: AptRepoSpec, repo_name: str, env: Environment) -> None:
    """Idempotently install the keyring, DEB822 sources, APT pins, and debconf seeds."""
    distro = read_distro(env) if repo.ppa is not None or repo.suites is None else None
    uri, suites, components = _deb822_source(repo, distro)
    keyring_dest = Path("/usr/share/keyrings") / f"{repo_name}.gpg"
    sources_dest = Path("/etc/apt/sources.list.d") / f"{repo_name}.sources"
    preferences_dest = Path("/etc/apt/preferences.d") / repo_name
    deb_arch = _deb_arch_for(env)
    expected_sources = _render_deb822(uri, suites, components, keyring_dest, deb_arch)
    expected_preferences = _render_preferences(repo)
    debconf = repo.resolved_debconf()

    needs_key = not keyring_dest.is_file()
    needs_sources = (
        not sources_dest.is_file()
        or sources_dest.read_text(encoding="utf-8", errors="replace")
        != expected_sources
    )
    needs_preferences = bool(expected_preferences) and (
        not preferences_dest.is_file()
        or preferences_dest.read_text(encoding="utf-8", errors="replace")
        != expected_preferences
    )
    if not needs_key and not needs_sources and not needs_preferences and not debconf:
        return

    work = Path(tempfile.mkdtemp(prefix=f"equip-apt-{repo_name}-"))
    try:
        if needs_key:
            key_url, fingerprint = _signing_key(repo, env)
            asc_path = work / f"{repo_name}.asc"
            gpg_path = work / f"{repo_name}.gpg"
            env.download_file(key_url, asc_path)
            if fingerprint is not None:
                _assert_fingerprint(env, asc_path, fingerprint)
            env.run_checked(
                ["gpg", "--dearmor", "--yes", "--output", str(gpg_path), str(asc_path)],
                f"Dearmor APT key for {repo_name}",
            )
            env.run_action(
                ["install", "-m", "0644", str(gpg_path), str(keyring_dest)],
                f"Install APT keyring for {repo_name}",
                privileged=True,
            )

        if needs_sources:
            src_tmp = work / f"{repo_name}.sources"
            src_tmp.write_text(expected_sources, encoding="utf-8")
            env.run_action(
                ["install", "-m", "0644", str(src_tmp), str(sources_dest)],
                f"Install APT sources for {repo_name}",
                privileged=True,
            )

        if needs_preferences:
            pref_tmp = work / f"{repo_name}.pref"
            pref_tmp.write_text(expected_preferences, encoding="utf-8")
            env.run_action(
                ["install", "-m", "0644", str(pref_tmp), str(preferences_dest)],
                f"Install APT preferences for {repo_name}",
                privileged=True,
            )

        if debconf:
            seed_tmp = work / f"{repo_name}.seed"
            seed_tmp.write_text("\n".join(debconf) + "\n", encoding="utf-8")
            env.run_action(
                ["debconf-set-selections", str(seed_tmp)],
                f"Apply debconf preseeding for {repo_name}",
                privileged=True,
            )
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _parse_dpkg_table(stdout: str) -> dict[str, str | None]:
    """Parse `dpkg-query -W -f=${Package}\t${Status}\t${Version}\n` output."""
    installed: dict[str, str | None] = {}
    for line in stdout.splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        pkg_name, state, version = parts
        if "install ok installed" in state:
            installed[pkg_name.strip()] = version.strip() or None
    return installed


class AptProvider(NativeProvider[AptSpec]):
    name = "apt"
    oses = ("linux",)
    executable = "apt"
    probe_executables = ("dpkg-query",)
    requires_privilege = True
    supports_batch_install = True
    supports_batch_update = True

    def parse_entry(self, raw: Any, context: str) -> AptSpec:
        if isinstance(raw, AptSpec):
            return raw
        payload = {"package": raw} if isinstance(raw, str) else raw
        try:
            return AptSpec.model_validate(payload)
        except ValidationError as exc:
            raise EquipError(format_validation_error(exc, context)) from exc

    def status(self, spec: AptSpec, env: Environment) -> InstallStatus:
        return self.status_many({"_": spec}, env)["_"]

    def status_many(
        self,
        specs: Mapping[str, AptSpec],
        env: Environment,
    ) -> dict[str, InstallStatus]:
        if not specs:
            return {}
        pkg_names = list(dict.fromkeys(spec.package for spec in specs.values()))
        # dpkg-query prints all installed matches even when some queried packages are missing (exit 1).
        output = env.run_checked(
            ["dpkg-query", "-W", "-f=${Package}\t${Status}\t${Version}\n", *pkg_names],
            "Query dpkg",
            accepted=(0, 1),
        )
        installed = _parse_dpkg_table(output)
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

    def prepare(
        self,
        specs: Mapping[str, AptSpec],
        env: Environment,
        *,
        action: BatchAction,
    ) -> None:
        del action
        seen_repos: set[str] = set()
        for spec in specs.values():
            if spec.repo is not None:
                repo_name = spec.repo.resolved_name(spec.package)
                if repo_name not in seen_repos:
                    seen_repos.add(repo_name)
                    _ensure_repo(spec.repo, repo_name, env)
        env.run_action(
            ["apt", "update", "-o", "APT::Update::Error-Mode=any"],
            "Refresh APT package index",
            privileged=True,
        )

    def install_argv(self, spec: AptSpec) -> Sequence[str]:
        return ["apt", "install", "-y", spec.package]

    def install_batch_argv(self, specs: Sequence[AptSpec]) -> Sequence[str]:
        return ["apt", "install", "-y", *(spec.package for spec in specs)]

    def update_argv(self, spec: AptSpec) -> Sequence[str]:
        return ["apt", "install", "-y", "--only-upgrade", spec.package]

    def update_batch_argv(self, specs: Sequence[AptSpec]) -> Sequence[str]:
        return [
            "apt",
            "install",
            "-y",
            "--only-upgrade",
            *(spec.package for spec in specs),
        ]
