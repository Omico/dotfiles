"""Shared TOML field types used by every platform section."""

from __future__ import annotations

from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)
from typing_extensions import TypeAliasType

from equip.errors import EquipError
from equip.platform import ArchName
from equip.platform import OsName as _OsNameLiteral


def _validate_unique_oses(values: list[_OsNameLiteral]) -> list[_OsNameLiteral]:
    if len(set(values)) != len(values):
        raise ValueError("os list must not contain duplicate entries")
    return values


def format_validation_error(exc: ValidationError, context: str) -> str:
    """Format a Pydantic ValidationError into a concise single-line EquipError message."""
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(segment) for segment in err["loc"])
        msg = err["msg"]
        parts.append(f"{loc}: {msg}" if loc else msg)
    return f"{context}: {'; '.join(parts)}"


NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
NonEmptyStrList = Annotated[list[NonEmptyStr], Field(min_length=1)]
PackageId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9-]*$")]
OsName = TypeAliasType("OsName", _OsNameLiteral)
UniqueOsList = Annotated[
    list[OsName],
    Field(min_length=1, json_schema_extra={"uniqueItems": True}),
    AfterValidator(_validate_unique_oses),
]

StringOrList = TypeAliasType("StringOrList", NonEmptyStr | NonEmptyStrList)


def normalize_str_or_list(value: str | list[str]) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    return tuple(value)


class _StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        populate_by_name=True,
    )


class ArchMap(_StrictModel):
    """Per-architecture mapping for arm64 and/or x86_64."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        json_schema_extra={"minProperties": 1},
    )

    arm64: NonEmptyStr | None = None
    x86_64: NonEmptyStr | None = None

    @model_validator(mode="after")
    def _require_at_least_one_arch(self) -> ArchMap:
        if self.arm64 is None and self.x86_64 is None:
            raise ValueError("expected at least one architecture entry (arm64/x86_64)")
        return self

    def get_for(self, arch: ArchName) -> str | None:
        return self.arm64 if arch == "arm64" else self.x86_64

    def as_dict(self) -> dict[ArchName, str]:
        result: dict[ArchName, str] = {}
        if self.arm64 is not None:
            result["arm64"] = self.arm64
        if self.x86_64 is not None:
            result["x86_64"] = self.x86_64
        return result


ArchOrString = TypeAliasType("ArchOrString", NonEmptyStr | ArchMap)


def resolve_arch_value(
    value: ArchOrString,
    arch: ArchName,
    *,
    arch_map: ArchMap | None = None,
    context: str,
) -> str:
    """Resolve an arch-keyed ArchMap or apply {arch} template substitution."""
    mapped_arch = (arch_map.get_for(arch) or arch) if arch_map is not None else arch
    if isinstance(value, ArchMap):
        template = value.get_for(arch)
        if template is None:
            raise EquipError(
                f"{context}: no entry configured for architecture '{arch}'."
            )
    else:
        template = value
    return template.replace("{arch}", mapped_arch)


class NativeSpec(_StrictModel):
    """Explicit table form for a native package manager entry."""

    package: NonEmptyStr


NativeEntry = TypeAliasType("NativeEntry", NonEmptyStr | NativeSpec)
