"""Thin CLI adapter: Typer parsing, colored plan/audit/outcome rendering, and exit codes."""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal, TextIO, cast

import typer
from rich.console import Console
from rich.text import Text
from typer.exceptions import TyperException

from equip.audit import ALL_AUDIT_RULES, AuditOptions, AuditReport, audit_packages
from equip.catalog.formatter import format_package_file
from equip.catalog.loader import (
    default_packages_dir,
    discover_manifest,
    load_manifest,
    load_packages,
)
from equip.catalog.models import ManifestEntry
from equip.catalog.schema import (
    build_manifest_schema,
    build_package_schema,
    render_schema_json,
    write_schemas,
)
from equip.engine import EquipEngine, select_packages
from equip.errors import EquipError
from equip.plan import (
    ActionOutcome,
    ExecutionPlan,
    PlanCommand,
    StatusOutcome,
)
from equip.platform import SUPPORTED_ARCHES, SUPPORTED_OSES
from equip.providers.registry import ProviderRegistry, default_provider_registry
from equip.runtime import ArchName, Environment, OsName

_AuditOs = Literal["darwin", "linux", "windows", "all"]
_AuditArch = Literal["arm64", "x86_64", "all"]
_SchemaTarget = Literal["package", "manifest"]
_DryRun = Annotated[
    bool,
    typer.Option(
        "--dry-run",
        help="Show planned actions without making any changes.",
    ),
]

_STATUS_STYLES = {
    "installed": "green",
    "missing": "yellow",
    "unavailable": "red",
}
_ACTION_LABELS = {
    "adopted": "adopted",
    "already_installed": "already installed",
    "installed": "installed",
    "repaired": "repaired",
    "updated": "updated",
    "up_to_date": "up to date",
    "skipped": "skipped",
}
_ACTION_STYLES = {
    "adopted": "green",
    "already_installed": "green",
    "installed": "green",
    "repaired": "yellow",
    "updated": "cyan",
    "up_to_date": "green",
    "skipped": "dim",
}
_PLAN_LABELS = {
    "adopt": "would adopt",
    "already_installed": "already installed",
    "install": "would install",
    "repair": "would repair integrations",
    "update": "would update",
    "skip": "would skip",
}
_PLAN_STYLES = {
    "adopt": "cyan",
    "already_installed": "green",
    "install": "yellow",
    "repair": "yellow",
    "update": "cyan",
    "skip": "dim",
}

app = typer.Typer(
    name="equip",
    help="Cross-platform software inventory, installation, and maintenance CLI.",
    no_args_is_help=True,
    add_completion=False,
    context_settings={"help_option_names": ["-h", "--help"]},
    epilog=(
        "Examples:\n"
        "  equip list\n"
        "  equip sync --dry-run\n"
        "  equip install ripgrep\n"
        "  equip adopt jq\n"
        "  equip audit --strict\n"
        "  equip format --check\n"
        "  equip schema package"
    ),
)


@dataclass
class _Invocation:
    env: Environment | None
    registry: ProviderRegistry | None
    stdout: TextIO
    stderr: TextIO
    packages_dir: Path | None = None
    manifest: Path | None = None
    os_override: OsName | None = None
    arch_override: ArchName | None = None
    non_interactive: bool = False


_current: ContextVar[_Invocation] = ContextVar("equip_cli_invocation")


def _console(stream: TextIO) -> Console:
    return Console(
        file=stream,
        highlight=False,
        soft_wrap=True,
        emoji=False,
        markup=False,
    )


def _print(console: Console, *parts: str | tuple[str, str]) -> None:
    console.print(Text.assemble(*parts))


def _package_ids(packages: list[str] | None) -> tuple[str, ...]:
    return tuple(packages or ())


def _split_rule_list(raw: str | None) -> frozenset[str] | None:
    if raw is None:
        return None
    parts = [item.strip() for item in raw.split(",") if item.strip()]
    return frozenset(parts)


def _active_env() -> Environment:
    inv = _current.get()
    if inv.env is not None:
        return inv.env
    return Environment.host(
        os_override=inv.os_override,
        arch_override=inv.arch_override,
        non_interactive=inv.non_interactive,
    )


def _packages_dir(active_env: Environment) -> Path:
    packages_dir = _current.get().packages_dir
    if packages_dir is not None:
        return packages_dir
    return default_packages_dir(active_env.env)


def _stdio() -> tuple[Console, Console]:
    inv = _current.get()
    return _console(inv.stdout), _console(inv.stderr)


def _registry() -> ProviderRegistry:
    registry = _current.get().registry
    if registry is not None:
        return registry
    return default_provider_registry()


def _session() -> tuple[Environment, ProviderRegistry, Path, Console, Console]:
    active_env = _active_env()
    stdout, stderr = _stdio()
    return active_env, _registry(), _packages_dir(active_env), stdout, stderr


def _show_cli_error(exc: TyperException, stdout: TextIO, stderr: TextIO) -> int:
    if type(exc).__name__ == "NoArgsIsHelpError":
        text = exc.format_message()
        stdout.write(text if text.endswith("\n") else f"{text}\n")
        return exc.exit_code
    err = _console(stderr)
    ctx = getattr(exc, "ctx", None)
    if ctx is not None and ctx.command.get_help_option(ctx) is not None:
        err.print(ctx.get_usage(), style="yellow")
        option = ctx.help_option_names[0]
        err.print(f"Try '{ctx.command_path} {option}' for help.", style="dim")
    err.print(f"error: {exc.format_message()}", style="red")
    return exc.exit_code


@app.callback()
def _configure(
    packages_dir: Annotated[
        Path | None,
        typer.Option(
            "--packages-dir",
            help="Directory containing package TOML definitions.",
            show_default=False,
        ),
    ] = None,
    manifest: Annotated[
        Path | None,
        typer.Option(
            "--manifest",
            help="Path to the user manifest TOML file.",
            show_default=False,
        ),
    ] = None,
    os_override: Annotated[
        OsName | None,
        typer.Option(
            "--os",
            help="Override host OS detection.",
            show_default=False,
        ),
    ] = None,
    arch_override: Annotated[
        ArchName | None,
        typer.Option(
            "--arch",
            help="Override host CPU architecture detection.",
            show_default=False,
        ),
    ] = None,
    non_interactive: Annotated[
        bool,
        typer.Option(
            "--non-interactive",
            help="Never prompt for passwords; fail fast if privilege escalation requires input.",
        ),
    ] = False,
) -> None:
    inv = _current.get()
    inv.packages_dir = packages_dir
    inv.manifest = manifest
    inv.os_override = os_override
    inv.arch_override = arch_override
    inv.non_interactive = non_interactive


@app.command(
    "list",
    help="List packages for the current platform and their installation status.",
    epilog="Examples:\n  equip list\n  equip --os linux list",
)
def list_packages() -> int:
    active_env, active_registry, packages_dir, stdout, stderr = _session()
    manifest = _load_manifest(active_env)
    catalog = load_packages(packages_dir, registry=active_registry)
    engine = EquipEngine(active_env, active_registry)
    targets = select_packages(catalog, active_env.os_name, manifest=manifest)
    return _render_status(engine.list(targets), stdout, stderr)


@app.command(
    "install",
    help="Install missing packages (specified names, or all missing from the manifest).",
    epilog="Examples:\n  equip install ripgrep\n  equip install --dry-run",
)
def install(
    packages: Annotated[
        list[str] | None,
        typer.Argument(help="Optional package IDs to install."),
    ] = None,
    dry_run: _DryRun = False,
) -> int:
    return _run_plan("install", _package_ids(packages), dry_run=dry_run)


@app.command(
    "sync",
    help="Install all missing packages declared in the manifest without uninstalling anything.",
    epilog="Examples:\n  equip sync\n  equip sync --dry-run",
)
def sync(dry_run: _DryRun = False) -> int:
    return _run_plan("sync", (), dry_run=dry_run)


@app.command(
    "adopt",
    help="Let equip manage updates for existing installations without reinstalling them.",
    epilog="Examples:\n  equip adopt jq --dry-run\n  equip adopt jq ripgrep",
)
def adopt(
    packages: Annotated[
        list[str], typer.Argument(help="Installed package IDs to manage.")
    ],
    dry_run: _DryRun = False,
) -> int:
    return _run_plan("adopt", packages, dry_run=dry_run)


@app.command(
    "update",
    help="Update packages installed or adopted by equip, regardless of the manifest.",
    epilog="Examples:\n  equip update\n  equip update ripgrep --dry-run",
)
def update(
    packages: Annotated[
        list[str] | None,
        typer.Argument(help="Optional package IDs to update."),
    ] = None,
    dry_run: _DryRun = False,
) -> int:
    return _run_plan("update", _package_ids(packages), dry_run=dry_run)


@app.command(
    "audit",
    help="Audit package definitions for schema, style, arch coverage, and optional online reachability.",
    epilog="Examples:\n  equip audit\n  equip audit --online --strict ripgrep",
)
def audit(
    packages: Annotated[
        list[str] | None,
        typer.Argument(help="Optional package IDs to audit (default: all packages)."),
    ] = None,
    audit_os: Annotated[
        _AuditOs,
        typer.Option("--os", help="Target OS to audit."),
    ] = "all",
    audit_arch: Annotated[
        _AuditArch,
        typer.Option("--arch", help="Target CPU architecture to audit."),
    ] = "all",
    online: Annotated[
        bool,
        typer.Option(
            "--online",
            help="Resolve upstream sources and probe download URLs over the network.",
        ),
    ] = False,
    strict: Annotated[
        bool,
        typer.Option("--strict", help="Treat style and metadata warnings as errors."),
    ] = False,
    installed: Annotated[
        bool,
        typer.Option(
            "--installed",
            help="Only audit packages currently installed on this host.",
        ),
    ] = False,
    fix: Annotated[
        bool,
        typer.Option(
            "--fix",
            help="Automatically rewrite package TOML files to canonical formatting.",
        ),
    ] = False,
    only: Annotated[
        str | None,
        typer.Option(
            "--only",
            help=f"Comma-separated subset of audit rules ({', '.join(sorted(ALL_AUDIT_RULES))}).",
            show_default=False,
        ),
    ] = None,
    except_rules: Annotated[
        str | None,
        typer.Option(
            "--except",
            help="Comma-separated audit rules to skip.",
            show_default=False,
        ),
    ] = None,
) -> int:
    active_env, active_registry, packages_dir, stdout, stderr = _session()
    manifest = _load_manifest(active_env)
    oses: tuple[OsName, ...] = (
        SUPPORTED_OSES if audit_os == "all" else (cast(OsName, audit_os),)
    )
    arches: tuple[ArchName, ...] = (
        SUPPORTED_ARCHES if audit_arch == "all" else (cast(ArchName, audit_arch),)
    )
    options = AuditOptions(
        oses=oses,
        arches=arches,
        online=online,
        strict=strict,
        fix=fix,
        installed_only=installed,
        only_rules=_split_rule_list(only),
        except_rules=_split_rule_list(except_rules),
    )
    report = audit_packages(
        packages_dir,
        active_env,
        package_ids=_package_ids(packages),
        manifest=manifest,
        registry=active_registry,
        options=options,
    )
    return _render_audit(report, stdout, stderr)


@app.command(
    "format",
    help="Format package definition TOML files into canonical equip layout.",
    epilog="Examples:\n  equip format\n  equip format --check ripgrep",
)
def format_packages(
    packages: Annotated[
        list[str] | None,
        typer.Argument(help="Optional package IDs to format (default: all packages)."),
    ] = None,
    check: Annotated[
        bool,
        typer.Option(
            "--check",
            help="Check formatting without modifying files; exit non-zero if changes are needed.",
        ),
    ] = False,
) -> int:
    stdout, stderr = _stdio()
    return _run_format(
        _packages_dir(_active_env()),
        _package_ids(packages),
        check_only=check,
        stdout=stdout,
        stderr=stderr,
    )


@app.command(
    "schema",
    help="Print or write JSON Schemas for equip package definitions and manifests.",
    epilog="Examples:\n  equip schema\n  equip schema manifest\n  equip schema --write",
)
def schema(
    target: Annotated[
        _SchemaTarget,
        typer.Argument(help="Schema to print to stdout."),
    ] = "package",
    write: Annotated[
        bool,
        typer.Option(
            "--write",
            help="Write package.schema.json and manifest.schema.json into equip/schemas/.",
        ),
    ] = False,
) -> int:
    inv = _current.get()
    stdout = _console(inv.stdout)
    if write:
        for path in write_schemas():
            stdout.print(f"wrote {path}", style="green")
        return 0
    schema_doc = (
        build_package_schema() if target == "package" else build_manifest_schema()
    )
    inv.stdout.write(render_schema_json(schema_doc))
    return 0


def _load_manifest(active_env: Environment) -> dict[str, ManifestEntry] | None:
    inv = _current.get()
    manifest_path = discover_manifest(
        inv.manifest, env=active_env.env, paths=active_env.paths
    )
    if manifest_path is None:
        return None
    return load_manifest(manifest_path)


def _run_plan(
    command: PlanCommand,
    package_ids: Sequence[str],
    *,
    dry_run: bool,
) -> int:
    active_env, active_registry, packages_dir, stdout, stderr = _session()
    manifest = _load_manifest(active_env) if command in ("install", "sync") else None
    catalog = load_packages(packages_dir, registry=active_registry)
    engine = EquipEngine(active_env, active_registry)
    targets = select_packages(
        catalog,
        active_env.os_name,
        explicit_ids=package_ids,
        manifest=manifest,
        require_manifest=command in ("sync", "install") and not package_ids,
    )
    plan = engine.plan(command, targets, report_unmanaged=bool(package_ids))
    if command == "update" and not plan.items:
        stdout.print(
            "No managed packages. Use 'equip adopt <package>' to manage an existing installation."
        )
        return 0
    if dry_run:
        return _render_plan(plan, stdout, stderr)
    return _render_actions(engine.apply(plan), stdout, stderr)


def _render_status(
    outcomes: Sequence[StatusOutcome],
    stdout: Console,
    stderr: Console,
) -> int:
    if not outcomes:
        stdout.print("No packages configured for this platform.")
        return 0

    id_width = max(len(item.package_id) for item in outcomes)
    failed = False
    for item in outcomes:
        if item.state == "unavailable":
            _print(
                stdout,
                (item.package_id.ljust(id_width), "bold"),
                "  ",
                ("unavailable", "red"),
            )
            if item.error:
                stderr.print(f"error: {item.error}", style="red")
            failed = True
            continue
        parts: list[str | tuple[str, str]] = [
            (item.package_id.ljust(id_width), "bold"),
            "  ",
            (item.state, _STATUS_STYLES[item.state]),
        ]
        if item.version:
            parts.append((f"  {item.version}", "dim"))
        if item.needs_repair:
            parts.append(("  (needs repair)", "yellow"))
        _print(stdout, *parts)
    return 1 if failed else 0


def _render_labeled(
    rows: Sequence[tuple[str, str, str | None, str | None]],
    labels: Mapping[str, str],
    styles: Mapping[str, str],
    stdout: Console,
    stderr: Console,
) -> int:
    failed = False
    for package_id, key, detail, error in rows:
        if key == "failed":
            stderr.print(f"error: {package_id}: {error}", style="red")
            failed = True
            continue
        parts: list[str | tuple[str, str]] = [
            (f"{package_id}: ", "bold"),
            (labels[key], styles[key]),
        ]
        if detail:
            parts.append((f" ({detail})", "dim"))
        _print(stdout, *parts)
    return 1 if failed else 0


def _render_actions(
    outcomes: Sequence[ActionOutcome],
    stdout: Console,
    stderr: Console,
) -> int:
    return _render_labeled(
        [(item.package_id, item.state, item.detail, item.error) for item in outcomes],
        _ACTION_LABELS,
        _ACTION_STYLES,
        stdout,
        stderr,
    )


def _render_plan(
    plan: ExecutionPlan,
    stdout: Console,
    stderr: Console,
) -> int:
    return _render_labeled(
        [
            (item.package_id, item.action, item.detail, item.error)
            for item in plan.items
        ],
        _PLAN_LABELS,
        _PLAN_STYLES,
        stdout,
        stderr,
    )


def _render_audit(
    report: AuditReport,
    stdout: Console,
    stderr: Console,
) -> int:
    failed_count = 0
    for result in report.results:
        if result.ok and not result.warnings:
            parts: list[str | tuple[str, str]] = [
                ("ok    ", "green"),
                (result.package_id, "bold"),
            ]
            if result.fixed:
                parts.append((" (formatted)", "dim"))
            _print(stdout, *parts)
            continue
        if result.ok:
            _print(stdout, ("warn  ", "yellow"), (result.package_id, "bold"))
            for finding in result.warnings:
                stdout.print(
                    f"  warning [{finding.rule}]: {finding.message}",
                    style="yellow",
                )
            continue
        failed_count += 1
        _print(stderr, ("fail  ", "red"), (result.package_id, "bold"))
        for finding in result.findings:
            stream = stderr if finding.severity == "error" else stdout
            stream.print(
                f"  {finding.severity} [{finding.rule}]: {finding.message}",
                style="red" if finding.severity == "error" else "yellow",
            )

    for finding in report.manifest_findings:
        stderr.print(f"error [{finding.rule}]: {finding.message}", style="red")

    total = len(report.results)
    if report.ok:
        stdout.print(f"Audited {total} package(s): passed.", style="green")
        return 0
    stderr.print(
        f"Audited {total} package(s): {failed_count} failed.",
        style="red",
    )
    return 1


def _run_format(
    packages_dir: Path,
    package_ids: Sequence[str],
    *,
    check_only: bool,
    stdout: Console,
    stderr: Console,
) -> int:
    if not packages_dir.is_dir():
        raise EquipError(f"Packages directory does not exist: {packages_dir}")
    if package_ids:
        files: list[Path] = []
        for pkg_id in package_ids:
            candidate = packages_dir / f"{pkg_id}.toml"
            if not candidate.is_file():
                raise EquipError(f"Unknown package: {pkg_id}")
            files.append(candidate)
    else:
        files = sorted(packages_dir.glob("*.toml"))

    changed_files: list[Path] = []
    for path in files:
        if format_package_file(path, write=not check_only):
            changed_files.append(path)
            if check_only:
                stderr.print(f"would reformat {path.name}", style="yellow")
            else:
                stdout.print(f"formatted {path.name}", style="green")

    if check_only and changed_files:
        stderr.print(
            f"{len(changed_files)} package file(s) would be reformatted.",
            style="yellow",
        )
        return 1
    if not changed_files:
        stdout.print(f"{len(files)} package file(s) already formatted.", style="green")
    return 0


def run(
    argv: Sequence[str] | None = None,
    *,
    env: Environment | None = None,
    registry: ProviderRegistry | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Execute the equip CLI and return a process exit code."""
    out = sys.stdout if stdout is None else stdout
    err = sys.stderr if stderr is None else stderr
    invocation = _Invocation(env=env, registry=registry, stdout=out, stderr=err)
    token = _current.set(invocation)
    try:
        try:
            result = app(
                None if argv is None else list(argv),
                standalone_mode=False,
                prog_name="equip",
            )
        except TyperException as exc:
            return _show_cli_error(exc, out, err)
        except EquipError as exc:
            _console(err).print(f"error: {exc}", style="red")
            return 1
        return result if isinstance(result, int) else 0
    finally:
        _current.reset(token)


def main() -> None:
    raise SystemExit(run())
