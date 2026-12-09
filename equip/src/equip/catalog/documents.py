"""Package catalog and user manifest TOML documents."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)
from typing_extensions import TypeAliasType

from equip.spec.common import (
    NonEmptyStr,
    OsName,
    PackageId,
    UniqueOsList,
)
from equip.spec.darwin import DarwinSpec
from equip.spec.linux import LinuxSpec
from equip.spec.windows import WindowsSpec


class _StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        populate_by_name=True,
    )


class PackageDocument(_StrictModel):
    """Declarative cross-platform package definition for equip."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        title="equip package definition",
        json_schema_extra={
            "anyOf": [
                {"required": ["darwin"]},
                {"required": ["linux"]},
                {"required": ["windows"]},
            ],
        },
    )

    name: NonEmptyStr = Field(description="Human-readable software name.")
    description: Annotated[str, StringConstraints(strip_whitespace=True)] | None = (
        Field(
            default=None,
            description="Concise single-line package summary.",
        )
    )
    auto_updates: StrictBool = Field(
        default=False,
        description="Default self-update behavior across all platforms (overridable per OS).",
    )
    darwin: DarwinSpec | None = None
    linux: LinuxSpec | None = None
    windows: WindowsSpec | None = None

    @model_validator(mode="after")
    def _require_platform_section(self) -> PackageDocument:
        if self.darwin is None and self.linux is None and self.windows is None:
            raise ValueError("package must define at least one platform section")
        return self


class ManifestEntrySpec(_StrictModel):
    """Structured manifest package entry with optional OS filter."""

    enabled: StrictBool = Field(default=True)
    os: OsName | UniqueOsList | None = Field(
        default=None,
        description="Restrict package installation to one or more operating systems.",
    )


ManifestEntry = TypeAliasType(
    "ManifestEntry", StrictBool | Literal["latest"] | ManifestEntrySpec
)


class ManifestDocument(_StrictModel):
    """Desired software inventory for equip sync and list."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        title="equip user manifest",
    )

    packages: dict[PackageId, ManifestEntry] = Field(
        default_factory=dict,
        description="Map of package ID to enabled flag, 'latest', or OS filter table.",
        json_schema_extra={"additionalProperties": False},
    )
