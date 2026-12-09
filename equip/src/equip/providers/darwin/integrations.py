"""Install and verify user-level CLI entrypoints, manpages, and shell completions from a macOS .app."""

from __future__ import annotations

import os
import secrets
import shlex
import stat
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from equip.errors import EquipError
from equip.runtime import UserPaths
from equip.spec.common import format_validation_error
from equip.spec.darwin import (
    CliCommandName,
    CliMode,
    CliSpec,
    CompletionsSpec,
    RelativePathStr,
    ShellName,
)

_CLI_MAP_ADAPTER: TypeAdapter[dict[CliCommandName, CliSpec]] = TypeAdapter(
    dict[CliCommandName, CliSpec]
)
_MANPAGES_ADAPTER: TypeAdapter[list[RelativePathStr]] = TypeAdapter(
    list[RelativePathStr]
)


@dataclass(frozen=True, slots=True)
class CliEntry:
    """Named CLI entrypoint exported from an installed application bundle."""

    name: str
    mode: CliMode
    target: str
    args: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class IntegrationSpec:
    """Post-install system integrations derived from an app bundle."""

    cli: tuple[CliEntry, ...] = ()
    manpages: tuple[str, ...] = ()
    completions: dict[ShellName, tuple[str, ...]] = field(default_factory=dict)

    def is_empty(self) -> bool:
        return not (self.cli or self.manpages or self.completions)


def parse_integrations(
    raw_platform: Mapping[str, Any], context: str
) -> IntegrationSpec:
    """Parse cli, manpages, and completions tables from a [darwin] platform table."""
    cli_entries: tuple[CliEntry, ...] = ()
    raw_cli = raw_platform.get("cli")
    if raw_cli is not None:
        if isinstance(raw_cli, Mapping) and all(
            isinstance(v, CliSpec) for v in raw_cli.values()
        ):
            parsed_cli: Mapping[str, CliSpec] = raw_cli
        else:
            try:
                parsed_cli = _CLI_MAP_ADAPTER.validate_python(raw_cli)
            except ValidationError as exc:
                raise EquipError(
                    format_validation_error(exc, f"{context}.cli")
                ) from exc
        cli_entries = tuple(
            CliEntry(
                name=cmd_name,
                mode=entry.mode,
                target=entry.target,
                args=tuple(entry.args or ()),
            )
            for cmd_name, entry in parsed_cli.items()
        )

    manpages: tuple[str, ...] = ()
    raw_manpages = raw_platform.get("manpages")
    if raw_manpages is not None:
        try:
            manpages = tuple(_MANPAGES_ADAPTER.validate_python(raw_manpages))
        except ValidationError as exc:
            raise EquipError(
                format_validation_error(exc, f"{context}.manpages")
            ) from exc

    completions: dict[ShellName, tuple[str, ...]] = {}
    raw_comp = raw_platform.get("completions")
    if raw_comp is not None:
        if isinstance(raw_comp, CompletionsSpec):
            parsed_comp = raw_comp
        else:
            try:
                parsed_comp = CompletionsSpec.model_validate(raw_comp)
            except ValidationError as exc:
                raise EquipError(
                    format_validation_error(exc, f"{context}.completions")
                ) from exc
        completions = parsed_comp.as_dict()

    return IntegrationSpec(
        cli=cli_entries,
        manpages=manpages,
        completions=completions,
    )


def _resolve_within(app_path: Path, relative: str, context: str) -> Path:
    base = app_path.resolve()
    target = (app_path / relative).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise EquipError(f"{context}: target escapes app bundle: {relative}") from exc
    if not target.exists():
        raise EquipError(f"{context}: target not found inside app bundle: {target}")
    return target


def _render_wrapper(target: Path, args: Sequence[str]) -> str:
    exec_parts = [shlex.quote(str(target)), *(shlex.quote(arg) for arg in args)]
    return f'#!/bin/sh\nexec {" ".join(exec_parts)} "$@"\n'


def _write_atomic_symlink(link_path: Path, target: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_link = (
        link_path.parent
        / f".{link_path.name}.equip-tmp-{os.getpid()}-{secrets.token_hex(4)}"
    )
    tmp_link.unlink(missing_ok=True)
    try:
        os.symlink(target, tmp_link)
        os.replace(tmp_link, link_path)
    except OSError as exc:
        tmp_link.unlink(missing_ok=True)
        raise EquipError(f"Failed to link '{link_path}' -> '{target}': {exc}") from exc


def _write_cli_wrapper(
    link_path: Path,
    target: Path,
    args: Sequence[str],
) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    script = _render_wrapper(target, args)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{link_path.name}.", dir=link_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(script)
        os.chmod(tmp_path, 0o755)
        os.replace(tmp_path, link_path)
    except OSError as exc:
        tmp_path.unlink(missing_ok=True)
        raise EquipError(f"Failed to write CLI wrapper '{link_path}': {exc}") from exc


def _manpage_section(manpage_path: Path) -> str:
    suffix = manpage_path.suffix.lstrip(".")
    if not suffix or not suffix[0].isalnum():
        raise EquipError(
            f"Cannot determine man section from filename '{manpage_path.name}'."
        )
    return f"man{suffix[0]}"


def _completion_dirs(paths: UserPaths) -> dict[ShellName, Path]:
    return {
        "bash": paths.data_dir / "bash-completion" / "completions",
        "fish": paths.data_dir / "fish" / "vendor_completions.d",
        "zsh": paths.data_dir / "zsh" / "site-functions",
    }


def _symlink_matches(link_path: Path, expected_target: Path) -> bool:
    if not link_path.is_symlink():
        return False
    try:
        return link_path.resolve() == expected_target.resolve()
    except OSError:
        return False


def integrations_need_repair(
    app_path: Path,
    integrations: IntegrationSpec,
    paths: UserPaths,
) -> bool:
    """Return True if any declared CLI, manpage, or completion integration has drifted."""
    if integrations.is_empty():
        return False

    for entry in integrations.cli:
        target = (app_path / entry.target).resolve()
        if not target.exists():
            continue
        destination = paths.bin_dir / entry.name
        if entry.mode == "wrapper":
            if not destination.is_file() or destination.is_symlink():
                return True
            try:
                mode = destination.stat().st_mode
                if not (mode & stat.S_IXUSR):
                    return True
                if destination.read_text(encoding="utf-8") != _render_wrapper(
                    target, entry.args
                ):
                    return True
            except OSError:
                return True
        else:
            if not _symlink_matches(destination, target):
                return True

    for rel_manpage in integrations.manpages:
        target = (app_path / rel_manpage).resolve()
        if not target.exists():
            continue
        try:
            section = _manpage_section(target)
        except EquipError:
            return True
        if not _symlink_matches(paths.data_dir / "man" / section / target.name, target):
            return True

    comp_dirs = _completion_dirs(paths)
    for shell, rel_paths in integrations.completions.items():
        base_dir = comp_dirs[shell]
        for rel_path in rel_paths:
            target = (app_path / rel_path).resolve()
            if not target.exists():
                continue
            if not _symlink_matches(base_dir / target.name, target):
                return True

    return False


def install_integrations(
    app_path: Path,
    integrations: IntegrationSpec,
    paths: UserPaths,
) -> None:
    """Install user-scoped CLI entrypoints, manpages, and shell completions."""
    for entry in integrations.cli:
        target = _resolve_within(app_path, entry.target, f"cli.{entry.name}")
        destination = paths.bin_dir / entry.name
        if entry.mode == "wrapper":
            _write_cli_wrapper(destination, target, entry.args)
        else:
            _write_atomic_symlink(destination, target)

    for rel_manpage in integrations.manpages:
        target = _resolve_within(app_path, rel_manpage, "manpages")
        section = _manpage_section(target)
        _write_atomic_symlink(paths.data_dir / "man" / section / target.name, target)

    comp_dirs = _completion_dirs(paths)
    for shell, rel_paths in integrations.completions.items():
        base_dir = comp_dirs[shell]
        for rel_path in rel_paths:
            target = _resolve_within(app_path, rel_path, f"completions.{shell}")
            _write_atomic_symlink(base_dir / target.name, target)


__all__ = [
    "CliEntry",
    "CliMode",
    "IntegrationSpec",
    "ShellName",
    "install_integrations",
    "integrations_need_repair",
    "parse_integrations",
]
