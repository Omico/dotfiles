"""macOS fields for a package TOML document."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StringConstraints,
    model_validator,
)
from typing_extensions import TypeAliasType

from equip.spec.common import (
    ArchMap,
    ArchOrString,
    NativeEntry,
    NonEmptyStr,
    StringOrList,
    _StrictModel,
    normalize_str_or_list,
)

ArchiveFormat = TypeAliasType("ArchiveFormat", Literal["dmg", "zip", "pkg"])
ARCHIVE_FORMATS: tuple[Literal["dmg", "zip", "pkg"], ...] = ("dmg", "zip", "pkg")

CliMode = Literal["wrapper", "symlink"]
ShellName = Literal["bash", "fish", "zsh"]


def _validate_relative_path(value: str) -> str:
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"path must stay inside the app bundle: {value}")
    return value


def _validate_cli_command_name(value: str) -> str:
    if "/" in value or value in (".", ".."):
        raise ValueError(f"invalid command name: {value!r}")
    return value


RelativePathStr = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
    AfterValidator(_validate_relative_path),
]
CliCommandName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
    AfterValidator(_validate_cli_command_name),
]


class SparkleSpec(_StrictModel):
    """Sparkle appcast XML feed source."""

    url: ArchOrString = Field(description="Sparkle appcast XML URL.")
    asset: ArchOrString | None = Field(
        default=None,
        description="Optional filename glob filter.",
    )
    format: ArchiveFormat | None = None
    arch_map: ArchMap | None = Field(
        default=None,
        description="Optional mapping from normalized equip arch (arm64/x86_64) to upstream arch token.",
    )


class UrlSpec(_StrictModel):
    """Direct macOS archive download URL configuration."""

    url: ArchOrString = Field(description="Download URL or template using {arch}.")
    arch_map: ArchMap | None = Field(
        default=None,
        description="Optional mapping from normalized equip arch (arm64/x86_64) to upstream arch token.",
    )


class GitHubSpec(_StrictModel):
    """GitHub Releases latest asset source."""

    repo: Annotated[
        str,
        StringConstraints(strip_whitespace=True, pattern=r"^[^/]+/[^/]+$"),
    ] = Field(description="GitHub repository in 'owner/repo' format.")
    asset: ArchOrString = Field(
        description="Asset filename glob (or arch-keyed globs)."
    )
    format: ArchiveFormat | None = None
    arch_map: ArchMap | None = Field(
        default=None,
        description="Optional mapping from normalized equip arch (arm64/x86_64) to upstream arch token.",
    )


class JsonSpec(_StrictModel):
    """Declarative JSON metadata endpoint source."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        populate_by_name=True,
        json_schema_extra={
            "anyOf": [
                {"required": ["url_path"]},
                {"required": ["version_path", "url_template"]},
            ],
        },
    )

    url: ArchOrString = Field(description="JSON API endpoint URL (supports {arch}).")
    url_path: ArchOrString | None = Field(
        default=None,
        description="Dot-separated JSON path to download URL (supports list indices).",
    )
    version_path: ArchOrString | None = Field(
        default=None,
        description="Optional dot-separated JSON path to upstream version string.",
    )
    url_template: ArchOrString | None = Field(
        default=None,
        description="Optional download URL template using {version} and {arch}.",
    )
    format: ArchiveFormat | None = None
    arch_map: ArchMap | None = Field(
        default=None,
        description="Optional mapping from normalized equip arch (arm64/x86_64) to upstream arch token.",
    )

    @model_validator(mode="after")
    def _validate_url_resolution_fields(self) -> JsonSpec:
        if self.url_path is None and (
            self.version_path is None or self.url_template is None
        ):
            raise ValueError(
                "json source requires 'url_path', or both 'version_path' and 'url_template'"
            )
        return self


class CliSpec(_StrictModel):
    """CLI entrypoint exported from a macOS .app bundle into ~/.local/bin."""

    mode: CliMode = Field(description="How to expose the CLI in ~/.local/bin.")
    target: RelativePathStr = Field(
        description="Relative path to executable inside the .app bundle."
    )
    args: list[str] = Field(
        default_factory=list,
        json_schema_extra={"default": []},
        description="Fixed arguments prepended by wrapper scripts.",
    )


class CompletionsSpec(_StrictModel):
    """Shell completion files inside a macOS .app bundle."""

    bash: StringOrList | None = None
    fish: StringOrList | None = None
    zsh: StringOrList | None = None

    @model_validator(mode="after")
    def _validate_paths(self) -> CompletionsSpec:
        for shell in ("bash", "fish", "zsh"):
            value = getattr(self, shell)
            if value is None:
                continue
            for item in normalize_str_or_list(value):
                _validate_relative_path(item)
        return self

    def as_dict(self) -> dict[ShellName, tuple[str, ...]]:
        result: dict[ShellName, tuple[str, ...]] = {}
        if self.bash is not None:
            result["bash"] = normalize_str_or_list(self.bash)
        if self.fish is not None:
            result["fish"] = normalize_str_or_list(self.fish)
        if self.zsh is not None:
            result["zsh"] = normalize_str_or_list(self.zsh)
        return result


DARWIN_DIRECT_SOURCE_DEPENDENT_KEYS: tuple[str, ...] = (
    "app",
    "cli",
    "completions",
    "manpages",
    "pkg",
)
DARWIN_DIRECT_SOURCE_SCHEMA: dict[str, JsonValue] = {
    "anyOf": [
        {"required": ["sparkle"]},
        {"required": ["url"]},
        {"required": ["github"]},
        {"required": ["json"]},
    ]
}

SparkleEntry = TypeAliasType("SparkleEntry", NonEmptyStr | SparkleSpec)
UrlEntry = TypeAliasType("UrlEntry", NonEmptyStr | ArchMap | UrlSpec)


class DarwinSpec(_StrictModel):
    """macOS installation backends and app integrations."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        populate_by_name=True,
        json_schema_extra={
            "anyOf": [
                {"required": ["sparkle"]},
                {"required": ["url"]},
                {"required": ["github"]},
                {"required": ["json"]},
                {"required": ["brew"]},
                {"required": ["cask"]},
            ],
        },
    )

    auto_updates: StrictBool | None = Field(
        default=None,
        description="Override top-level auto_updates for macOS.",
    )
    recommended: Literal["darwin-app", "brew", "cask"] | None = Field(
        default=None,
        description="Declared provider to prefer for a fresh installation.",
    )
    app: NonEmptyStr | None = Field(
        default=None,
        description="Bundle name or absolute path (defaults to '<name>.app').",
    )
    pkg: NonEmptyStr | None = Field(
        default=None,
        description="Optional .pkg installer filename inside a mounted DMG.",
    )
    sparkle: SparkleEntry | None = Field(
        default=None,
        description="Sparkle appcast XML feed source.",
    )
    url: UrlEntry | None = Field(
        default=None,
        description="Direct download URL (string, arch table, or table with arch_map).",
    )
    format: ArchiveFormat | None = Field(
        default=None,
        description="Archive format when the download URL path does not end in .dmg, .zip, or .pkg.",
    )
    github: GitHubSpec | None = Field(
        default=None,
        description="GitHub Releases latest asset source.",
    )
    json_source: JsonSpec | None = Field(
        default=None,
        alias="json",
        description="Declarative JSON metadata endpoint source.",
    )
    brew: NativeEntry | None = Field(
        default=None,
        description="Package name in Homebrew formula.",
    )
    cask: NativeEntry | None = Field(
        default=None,
        description="Package name in Homebrew cask.",
    )
    cli: dict[CliCommandName, CliSpec] | None = Field(
        default=None,
        description="CLI entrypoints exported to ~/.local/bin.",
    )
    manpages: list[RelativePathStr] | None = Field(
        default=None,
        description="Relative paths to manpage files inside the .app bundle.",
    )
    completions: CompletionsSpec | None = Field(
        default=None,
        description="Shell completion files inside the .app bundle.",
    )

    @model_validator(mode="after")
    def _validate_darwin_spec(self) -> DarwinSpec:
        direct_sources = [
            name
            for name, val in (
                ("sparkle", self.sparkle),
                ("url", self.url),
                ("github", self.github),
                ("json", self.json_source),
            )
            if val is not None
        ]
        if len(direct_sources) > 1:
            raise ValueError(
                f"multiple direct sources defined: {', '.join(direct_sources)}"
            )
        has_direct = bool(direct_sources)
        if self.recommended and not (
            has_direct
            if self.recommended == "darwin-app"
            else getattr(self, self.recommended) is not None
        ):
            raise ValueError(
                f"recommended provider '{self.recommended}' is not declared"
            )
        if not has_direct:
            orphans = [
                name
                for name, val in (
                    ("app", self.app),
                    ("pkg", self.pkg),
                    ("cli", self.cli),
                    ("manpages", self.manpages),
                    ("completions", self.completions),
                )
                if val is not None
            ]
            if orphans:
                raise ValueError(
                    f"fields require a direct download source: {', '.join(orphans)}"
                )
        if not has_direct and self.brew is None and self.cask is None:
            raise ValueError("darwin section must define at least one backend")
        if self.format is not None and self.url is None:
            raise ValueError("format requires a url source")
        return self
