"""Per-user installation receipts for equip update."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from pydantic import BaseModel, ValidationError

from equip.catalog.models import Package
from equip.errors import EquipError
from equip.providers.darwin.provider import DarwinAppSpec, resolve_app_path
from equip.runtime import Environment
from equip.spec.linux import ScriptSpec


class _Receipt(BaseModel):
    provider: str
    target: str


def _path(env: Environment, package_id: str) -> Path:
    return (
        env.paths.data_dir
        / "equip"
        / "managed"
        / env.os_name
        / f"pkg-{package_id}.json"
    )


def _target(env: Environment, spec: Any) -> str:
    if isinstance(spec, str):
        return spec
    if isinstance(spec, DarwinAppSpec):
        return str(resolve_app_path(spec, env.paths))
    if isinstance(spec, ScriptSpec):
        return spec.check
    return spec.package


def record_installation(
    env: Environment, package_id: str, provider: str, spec: Any
) -> None:
    path = _path(env, package_id)
    receipt = _Receipt(provider=provider, target=_target(env, spec))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as staging:
            temp = Path(staging) / path.name
            temp.write_text(receipt.model_dump_json(), encoding="utf-8")
            temp.replace(path)
    except OSError as exc:
        raise EquipError(f"Cannot record management of '{package_id}': {exc}") from exc


def managed_package(env: Environment, pkg: Package) -> Package | None:
    """Limit probing to the recorded installation, even after a catalog change."""
    path = _path(env, pkg.package_id)
    try:
        receipt = _Receipt.model_validate_json(path.read_bytes())
    except FileNotFoundError:
        return None
    except (OSError, ValidationError) as exc:
        raise EquipError(f"Cannot read installation receipt '{path}': {exc}") from exc
    spec = pkg.specs_for(env.os_name).get(receipt.provider)
    if spec is None or _target(env, spec) != receipt.target:
        return None
    return replace(pkg, specs_by_os={env.os_name: {receipt.provider: spec}})
