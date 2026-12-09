"""Modular brew-audit-inspired verification engine for equip package definitions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from equip.catalog.formatter import format_package_file
from equip.catalog.loader import load_package
from equip.catalog.models import (
    ManifestEntry,
    Package,
)
from equip.errors import EquipError
from equip.platform import SUPPORTED_ARCHES, SUPPORTED_OSES
from equip.providers.darwin.provider import DarwinAppSpec, resolve_app_path
from equip.providers.darwin.sources import DirectUrlConfig, infer_archive_format
from equip.providers.registry import (
    DEBIAN_PROVIDERS,
    FEDORA_PROVIDERS,
    ProviderRegistry,
    default_provider_registry,
    fresh_provider,
)
from equip.runtime import ArchName, Environment, OsName
from equip.spec.common import resolve_arch_value
from equip.spec.darwin import (
    GitHubSpec,
    JsonSpec,
    SparkleSpec,
)
from equip.spec.linux import (
    AptSpec,
    DebSpec,
    RpmManagerSpec,
    RpmSpec,
    ScriptSpec,
)

Severity = Literal["error", "warning"]

ALL_AUDIT_RULES: frozenset[str] = frozenset(
    {
        "schema",
        "arch_coverage",
        "integrations",
        "metadata",
        "style",
        "installed_bundle",
        "online_source",
        "manifest",
    }
)


@dataclass(frozen=True, slots=True)
class AuditFinding:
    """One diagnostic emitted by a named audit rule."""

    rule: str
    severity: Severity
    message: str


@dataclass(frozen=True, slots=True)
class PackageAuditResult:
    """Aggregated audit findings for one package TOML file."""

    package_id: str
    path: Path
    findings: tuple[AuditFinding, ...] = ()
    fixed: bool = False

    @property
    def errors(self) -> tuple[AuditFinding, ...]:
        return tuple(f for f in self.findings if f.severity == "error")

    @property
    def warnings(self) -> tuple[AuditFinding, ...]:
        return tuple(f for f in self.findings if f.severity == "warning")

    @property
    def ok(self) -> bool:
        return not self.errors


@dataclass(frozen=True, slots=True)
class AuditReport:
    """Complete result of auditing one or more package definitions."""

    results: tuple[PackageAuditResult, ...]
    manifest_findings: tuple[AuditFinding, ...] = ()

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.results) and not any(
            f.severity == "error" for f in self.manifest_findings
        )


@dataclass(frozen=True, slots=True)
class AuditOptions:
    """Configuration controlling which audit rules and matrix dimensions run."""

    oses: tuple[OsName, ...] = SUPPORTED_OSES
    arches: tuple[ArchName, ...] = SUPPORTED_ARCHES
    online: bool = False
    strict: bool = False
    fix: bool = False
    installed_only: bool = False
    only_rules: frozenset[str] | None = None
    except_rules: frozenset[str] | None = None

    def rule_enabled(self, rule: str) -> bool:
        if self.only_rules is not None and rule not in self.only_rules:
            return False
        return not (self.except_rules is not None and rule in self.except_rules)

    def validate_rules(self) -> None:
        unknown: set[str] = set()
        if self.only_rules is not None:
            unknown |= self.only_rules - ALL_AUDIT_RULES
        if self.except_rules is not None:
            unknown |= self.except_rules - ALL_AUDIT_RULES
        if unknown:
            raise EquipError(
                f"Unknown audit rule(s): {', '.join(sorted(unknown))}. "
                f"Valid rules: {', '.join(sorted(ALL_AUDIT_RULES))}."
            )


class _PackageAuditor:
    """Accumulates findings across independent audit_* rules for one package."""

    def __init__(
        self,
        path: Path,
        env: Environment,
        registry: ProviderRegistry,
        options: AuditOptions,
    ) -> None:
        self.path = path
        self.package_id = path.stem
        self.env = env
        self.registry = registry
        self.options = options
        self.findings: list[AuditFinding] = []
        self.fixed = False

    def add_error(self, rule: str, message: str) -> None:
        self.findings.append(AuditFinding(rule=rule, severity="error", message=message))

    def add_strict(self, rule: str, message: str) -> None:
        severity: Severity = "error" if self.options.strict else "warning"
        self.findings.append(
            AuditFinding(rule=rule, severity=severity, message=message)
        )

    def _audit_style(self) -> None:
        if not self.options.rule_enabled("style"):
            return
        try:
            changed = format_package_file(self.path, write=self.options.fix)
        except EquipError as exc:
            self.add_error("style", str(exc))
            return
        if changed:
            if self.options.fix:
                self.fixed = True
            else:
                self.add_strict(
                    "style",
                    "File is not canonically formatted (run `equip format` or `equip audit --fix`).",
                )

    def _audit_arch_coverage(self, pkg: Package) -> None:
        if not self.options.rule_enabled("arch_coverage"):
            return
        if "darwin" in self.options.oses:
            darwin_spec = pkg.specs_for("darwin").get("darwin-app")
            if isinstance(darwin_spec, DarwinAppSpec):
                cfg = darwin_spec.source.config
                for arch in self.options.arches:
                    try:
                        if isinstance(cfg, DirectUrlConfig):
                            resolved = resolve_arch_value(
                                cfg.url,
                                arch,
                                arch_map=cfg.arch_map,
                                context="darwin.url",
                            )
                            infer_archive_format(resolved, cfg.format)
                        elif isinstance(cfg, GitHubSpec):
                            resolve_arch_value(
                                cfg.asset,
                                arch,
                                arch_map=cfg.arch_map,
                                context="darwin.github.asset",
                            )
                        elif isinstance(cfg, SparkleSpec):
                            resolve_arch_value(
                                cfg.url,
                                arch,
                                arch_map=cfg.arch_map,
                                context="darwin.sparkle.url",
                            )
                            if cfg.asset is not None:
                                resolve_arch_value(
                                    cfg.asset,
                                    arch,
                                    arch_map=cfg.arch_map,
                                    context="darwin.sparkle.asset",
                                )
                        elif isinstance(cfg, JsonSpec):
                            resolve_arch_value(
                                cfg.url,
                                arch,
                                arch_map=cfg.arch_map,
                                context="darwin.json.url",
                            )
                            if cfg.url_path is not None:
                                resolve_arch_value(
                                    cfg.url_path,
                                    arch,
                                    arch_map=cfg.arch_map,
                                    context="darwin.json.url_path",
                                )
                            if cfg.version_path is not None:
                                resolve_arch_value(
                                    cfg.version_path,
                                    arch,
                                    arch_map=cfg.arch_map,
                                    context="darwin.json.version_path",
                                )
                            if cfg.url_template is not None:
                                resolve_arch_value(
                                    cfg.url_template,
                                    arch,
                                    arch_map=cfg.arch_map,
                                    context="darwin.json.url_template",
                                )
                    except EquipError as exc:
                        self.add_error("arch_coverage", f"[{arch}] {exc}")

        if "linux" in self.options.oses:
            deb_spec = pkg.specs_for("linux").get("deb")
            if isinstance(deb_spec, DebSpec):
                for arch in self.options.arches:
                    try:
                        deb_spec.resolve_url(arch)
                    except EquipError as exc:
                        self.add_error("arch_coverage", f"[{arch}] {exc}")
            rpm_spec = pkg.specs_for("linux").get("rpm")
            if isinstance(rpm_spec, RpmSpec):
                for arch in self.options.arches:
                    try:
                        rpm_spec.resolve_url(arch)
                    except EquipError as exc:
                        self.add_error("arch_coverage", f"[{arch}] {exc}")

    def _audit_integrations(self, pkg: Package) -> None:
        if not self.options.rule_enabled("integrations"):
            return
        if "darwin" not in self.options.oses:
            return
        darwin_spec = pkg.specs_for("darwin").get("darwin-app")
        if not isinstance(darwin_spec, DarwinAppSpec):
            return
        seen_cmds: set[str] = set()
        for entry in darwin_spec.integrations.cli:
            if entry.name in seen_cmds:
                self.add_error(
                    "integrations", f"Duplicate CLI command name: '{entry.name}'."
                )
            seen_cmds.add(entry.name)
        for rel_man in darwin_spec.integrations.manpages:
            suffix = Path(rel_man).suffix.lstrip(".")
            if not suffix or not suffix[0].isalnum():
                self.add_error(
                    "integrations",
                    f"Cannot determine man section from '{rel_man}'.",
                )

    def _check_https(self, url: str, label: str) -> None:
        if url.startswith("http://"):
            self.add_strict("metadata", f"{label} uses insecure HTTP URL: {url}")

    def _audit_metadata(self, pkg: Package) -> None:
        if not self.options.rule_enabled("metadata"):
            return
        if not pkg.meta.description:
            self.add_strict("metadata", "Missing top-level 'description'.")

        for os_name in self.options.oses:
            names = set(pkg.specs_for(os_name))
            choices = (
                (names - DEBIAN_PROVIDERS, names - FEDORA_PROVIDERS)
                if os_name == "linux"
                else (names,)
            )
            for available in choices:
                if (
                    available
                    and fresh_provider(available, pkg.recommended_by_os.get(os_name))
                    is None
                ):
                    self.add_strict(
                        "metadata",
                        f"Ambiguous providers in [{os_name}]: {', '.join(sorted(available))}. Set recommended.",
                    )
                    break

        darwin_spec = pkg.specs_for("darwin").get("darwin-app")
        if isinstance(darwin_spec, DarwinAppSpec) and "darwin" in self.options.oses:
            cfg = darwin_spec.source.config
            if isinstance(cfg, DirectUrlConfig):
                if not pkg.auto_updates_for("darwin"):
                    self.add_strict(
                        "metadata",
                        "Direct URL darwin app without version metadata should set auto_updates = true.",
                    )
                if isinstance(cfg.url, str):
                    self._check_https(cfg.url, "darwin.url")
                else:
                    for arch, u in cfg.url.as_dict().items():
                        self._check_https(u, f"darwin.url.{arch}")
            elif isinstance(cfg, SparkleSpec) and isinstance(cfg.url, str):
                self._check_https(cfg.url, "darwin.sparkle")
            elif isinstance(cfg, JsonSpec) and isinstance(cfg.url, str):
                self._check_https(cfg.url, "darwin.json.url")

        if "linux" in self.options.oses:
            apt_spec = pkg.specs_for("linux").get("apt")
            if isinstance(apt_spec, AptSpec) and apt_spec.repo is not None:
                repo = apt_spec.repo
                if repo.uri is not None:
                    self._check_https(repo.uri, "linux.apt.repo.uri")
                if repo.key is not None:
                    self._check_https(repo.key, "linux.apt.repo.key")
            dnf_spec = pkg.specs_for("linux").get("dnf")
            if isinstance(dnf_spec, RpmManagerSpec) and dnf_spec.repo is not None:
                self._check_https(dnf_spec.repo.baseurl, "linux.dnf.repo.baseurl")
                self._check_https(dnf_spec.repo.gpgkey, "linux.dnf.repo.gpgkey")
            script_spec = pkg.specs_for("linux").get("script")
            if isinstance(script_spec, ScriptSpec):
                self._check_https(script_spec.url, "linux.script.url")

    def _audit_installed_bundle(self, pkg: Package) -> None:
        if not self.options.rule_enabled("installed_bundle"):
            return
        if self.env.os_name != "darwin" or "darwin" not in self.options.oses:
            return
        darwin_spec = pkg.specs_for("darwin").get("darwin-app")
        if not isinstance(darwin_spec, DarwinAppSpec):
            return
        app_path = resolve_app_path(darwin_spec, self.env.paths)
        if not app_path.exists():
            return

        base = app_path.resolve()
        targets: list[tuple[str, str]] = [
            (f"cli.{entry.name}", entry.target)
            for entry in darwin_spec.integrations.cli
        ]
        targets.extend(("manpages", rel) for rel in darwin_spec.integrations.manpages)
        for shell, rels in darwin_spec.integrations.completions.items():
            targets.extend((f"completions.{shell}", rel) for rel in rels)

        for label, rel in targets:
            resolved = (app_path / rel).resolve()
            try:
                resolved.relative_to(base)
            except ValueError:
                self.add_error(
                    "installed_bundle",
                    f"{label}: '{rel}' escapes '{app_path.name}'.",
                )
                continue
            if not resolved.exists():
                self.add_error(
                    "installed_bundle",
                    f"{label}: target '{rel}' does not exist inside '{app_path}'.",
                )

    def _audit_online_source(self, pkg: Package) -> None:
        if not self.options.online or not self.options.rule_enabled("online_source"):
            return
        checked_urls: set[str] = set()

        def _probe(url: str, label: str) -> None:
            if "$" in url or "{" in url or url in checked_urls:
                return
            checked_urls.add(url)
            try:
                self.env.probe_url(url)
            except EquipError as exc:
                self.add_error("online_source", f"{label}: {exc}")

        if "darwin" in self.options.oses:
            darwin_spec = pkg.specs_for("darwin").get("darwin-app")
            if isinstance(darwin_spec, DarwinAppSpec):
                for arch in self.options.arches:
                    arch_env = replace(self.env, os_name="darwin", arch=arch)
                    try:
                        artifact = darwin_spec.source.resolve(arch_env)
                    except EquipError as exc:
                        self.add_error("online_source", f"darwin[{arch}]: {exc}")
                        continue
                    _probe(artifact.url, f"darwin[{arch}]")

        if "linux" in self.options.oses:
            linux_specs = pkg.specs_for("linux")
            apt_spec = linux_specs.get("apt")
            if isinstance(apt_spec, AptSpec) and apt_spec.repo is not None:
                repo = apt_spec.repo
                if repo.key is not None:
                    _probe(repo.key, "linux.apt.repo.key")
                elif repo.ppa is not None:
                    _probe(repo.ppa_launchpad_url(), "linux.apt.repo.ppa")
            dnf_spec = linux_specs.get("dnf")
            if isinstance(dnf_spec, RpmManagerSpec) and dnf_spec.repo is not None:
                _probe(dnf_spec.repo.gpgkey, "linux.dnf.repo.gpgkey")
            deb_spec = linux_specs.get("deb")
            if isinstance(deb_spec, DebSpec):
                for arch in self.options.arches:
                    try:
                        deb_url = deb_spec.resolve_url(arch)
                    except EquipError as exc:
                        self.add_error("online_source", f"linux.deb[{arch}]: {exc}")
                        continue
                    _probe(deb_url, f"linux.deb[{arch}]")
            rpm_spec = linux_specs.get("rpm")
            if isinstance(rpm_spec, RpmSpec):
                for arch in self.options.arches:
                    try:
                        rpm_url = rpm_spec.resolve_url(arch)
                    except EquipError as exc:
                        self.add_error("online_source", f"linux.rpm[{arch}]: {exc}")
                        continue
                    _probe(rpm_url, f"linux.rpm[{arch}]")
            script_spec = linux_specs.get("script")
            if isinstance(script_spec, ScriptSpec):
                _probe(script_spec.url, "linux.script")

    def run(self) -> tuple[PackageAuditResult, Package | None]:
        pkg: Package | None = None
        if self.options.rule_enabled("schema"):
            try:
                pkg = load_package(self.path, registry=self.registry)
            except EquipError as exc:
                self.add_error("schema", str(exc))
                return (
                    PackageAuditResult(
                        package_id=self.package_id,
                        path=self.path,
                        findings=tuple(self.findings),
                    ),
                    None,
                )
        else:
            try:
                pkg = load_package(self.path, registry=self.registry)
            except EquipError:
                pkg = None

        self._audit_style()
        if pkg is not None:
            self._audit_arch_coverage(pkg)
            self._audit_integrations(pkg)
            self._audit_metadata(pkg)
            self._audit_installed_bundle(pkg)
            self._audit_online_source(pkg)

        return (
            PackageAuditResult(
                package_id=self.package_id,
                path=self.path,
                findings=tuple(self.findings),
                fixed=self.fixed,
            ),
            pkg,
        )


def audit_packages(
    packages_dir: Path,
    env: Environment,
    *,
    package_ids: Sequence[str] = (),
    manifest: Mapping[str, ManifestEntry] | None = None,
    registry: ProviderRegistry | None = None,
    options: AuditOptions | None = None,
) -> AuditReport:
    """Audit selected or all package TOML files in packages_dir without failing fast."""
    if not packages_dir.is_dir():
        raise EquipError(f"Packages directory does not exist: {packages_dir}")

    active_registry = registry if registry is not None else default_provider_registry()
    active_options = options if options is not None else AuditOptions()
    active_options.validate_rules()

    if package_ids:
        files: list[Path] = []
        for pkg_id in package_ids:
            candidate = packages_dir / f"{pkg_id}.toml"
            if not candidate.is_file():
                raise EquipError(f"Unknown package: {pkg_id}")
            files.append(candidate)
    else:
        files = sorted(packages_dir.glob("*.toml"))

    loaded_packages: dict[str, Package] = {}
    results: list[PackageAuditResult] = []
    for file_path in files:
        auditor = _PackageAuditor(file_path, env, active_registry, active_options)
        result, pkg = auditor.run()
        if pkg is not None:
            loaded_packages[pkg.package_id] = pkg
        results.append(result)

    if active_options.installed_only:
        host_pkgs = [
            pkg for pkg in loaded_packages.values() if pkg.supports_os(env.os_name)
        ]
        probed = active_registry.probe_batch(host_pkgs, env)
        installed_ids = {
            pkg_id
            for pkg_id, entry in probed.items()
            if not isinstance(entry, EquipError) and entry[2].installed
        }
        results = [r for r in results if r.package_id in installed_ids]

    manifest_findings: list[AuditFinding] = []
    if (
        manifest is not None
        and not package_ids
        and active_options.rule_enabled("manifest")
    ):
        known_ids = {file_path.stem for file_path in files}
        for pkg_id, entry in manifest.items():
            if entry.enabled and pkg_id not in known_ids:
                manifest_findings.append(
                    AuditFinding(
                        rule="manifest",
                        severity="error",
                        message=f"Manifest references unknown package '{pkg_id}'.",
                    )
                )

    return AuditReport(
        results=tuple(results),
        manifest_findings=tuple(manifest_findings),
    )
