"""Download source resolvers for macOS direct application installs (with arch & JSON support)."""

from __future__ import annotations

import fnmatch
import json
import posixpath
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Generic, Protocol, TypeVar

from packaging.version import InvalidVersion, Version
from pydantic import ValidationError

from equip.errors import EquipError
from equip.platform import SUPPORTED_ARCHES
from equip.runtime import Environment
from equip.spec.common import (
    ArchMap,
    ArchOrString,
    format_validation_error,
    resolve_arch_value,
)
from equip.spec.darwin import (
    ARCHIVE_FORMATS,
    ArchiveFormat,
    GitHubSpec,
    JsonSpec,
    SparkleSpec,
    UrlSpec,
)

MACOS_SPARKLE_OS_VALUES = frozenset({"macos", "osx", "darwin"})
_MIN_VERSION = Version("0")

ConfigT = TypeVar("ConfigT")


@dataclass(frozen=True, slots=True)
class ResolvedArtifact:
    """Concrete download URL, archive format, and optional upstream version."""

    url: str
    archive_format: ArchiveFormat
    version: str | None = None


def infer_archive_format(
    url: str,
    explicit: ArchiveFormat | None = None,
) -> ArchiveFormat:
    """Determine archive format from explicit override or URL path suffix."""
    if explicit is not None:
        return explicit
    parsed = urllib.parse.urlparse(url)
    name = posixpath.basename(parsed.path).lower()
    for suffix in ARCHIVE_FORMATS:
        if name.endswith(f".{suffix}"):
            return suffix
    raise EquipError(
        f"Cannot infer archive format from URL '{url}'; set 'format' explicitly."
    )


def _coerce_archive_format(value: Any, context: str) -> ArchiveFormat | None:
    """Return a darwin-section archive format, or None when the key is omitted."""
    if value is None:
        return None
    if isinstance(value, str):
        for archive_format in ARCHIVE_FORMATS:
            if value == archive_format:
                return archive_format
    allowed = ", ".join(ARCHIVE_FORMATS)
    raise EquipError(f"{context}: format must be one of {allowed}.")


class SourceResolver(Protocol[ConfigT]):
    """Contract for resolving a package's download source into a concrete artifact."""

    key: str

    def parse(self, raw: Any, context: str) -> ConfigT: ...

    def resolve(self, config: ConfigT, env: Environment) -> ResolvedArtifact: ...


@dataclass(frozen=True, slots=True)
class BoundSource(Generic[ConfigT]):
    """Pairs a SourceResolver with its validated config."""

    resolver: SourceResolver[ConfigT]
    config: ConfigT

    def resolve(self, env: Environment) -> ResolvedArtifact:
        return self.resolver.resolve(self.config, env)


# ---------------------------------------------------------------------------
# Sparkle appcast
# ---------------------------------------------------------------------------


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _attr(element: ET.Element, name: str) -> str | None:
    for key, value in element.attrib.items():
        if _local_name(key) == name:
            return value
    return None


def _child_text(element: ET.Element, name: str) -> str | None:
    for child in element:
        if _local_name(child.tag) == name and child.text:
            text = child.text.strip()
            if text:
                return text
    return None


def _parse_version(raw: str | None) -> Version | None:
    if not raw:
        return None
    try:
        return Version(raw.strip())
    except InvalidVersion:
        return None


def _is_stable(version: Version | None, channel: str | None = None) -> bool:
    if channel and channel.strip().lower() not in {"", "stable", "release"}:
        return False
    if version is None:
        return False
    return not (version.is_prerelease or version.is_devrelease)


@dataclass(frozen=True, slots=True)
class _SparkleCandidate:
    url: str
    short_version: str | None
    build_version: str | None
    channel: str | None
    index: int

    @property
    def display_version(self) -> str | None:
        return self.short_version or self.build_version

    def sort_key(self) -> tuple[int, Version, Version, int]:
        parsed_short = _parse_version(self.short_version)
        parsed_build = _parse_version(self.build_version)
        return (
            1 if _is_stable(parsed_short, self.channel) else 0,
            parsed_short or _MIN_VERSION,
            parsed_build or _MIN_VERSION,
            self.index,
        )


def parse_sparkle_feed(
    xml_text: str,
    *,
    asset_glob: str | None = None,
    explicit_format: ArchiveFormat | None = None,
) -> ResolvedArtifact:
    """Pick the latest matching macOS enclosure from a Sparkle appcast feed."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise EquipError(f"Failed to parse Sparkle appcast XML: {exc}") from exc

    candidates: list[_SparkleCandidate] = []
    index = 0
    for item in root.iter():
        if _local_name(item.tag) != "item":
            continue
        item_short = _child_text(item, "shortVersionString")
        item_build = _child_text(item, "version")
        item_channel = _child_text(item, "channel")

        # Direct child <enclosure> only; ignore <sparkle:deltas>.
        for child in item:
            if _local_name(child.tag) != "enclosure":
                continue
            url = _attr(child, "url")
            if not url:
                continue
            target_os = _attr(child, "os")
            if target_os and target_os.strip().lower() not in MACOS_SPARKLE_OS_VALUES:
                continue
            if asset_glob is not None:
                filename = posixpath.basename(urllib.parse.urlparse(url).path)
                if not fnmatch.fnmatch(filename, asset_glob):
                    continue
            candidates.append(
                _SparkleCandidate(
                    url=url.strip(),
                    short_version=_attr(child, "shortVersionString") or item_short,
                    build_version=_attr(child, "version") or item_build,
                    channel=item_channel,
                    index=index,
                )
            )
            index += 1

    if not candidates:
        raise EquipError(
            "No matching macOS release enclosure found in Sparkle appcast."
        )

    winner = max(candidates, key=lambda item: item.sort_key())
    return ResolvedArtifact(
        url=winner.url,
        archive_format=infer_archive_format(winner.url, explicit_format),
        version=winner.display_version,
    )


class SparkleSourceResolver:
    key = "sparkle"

    def parse(self, raw: Any, context: str) -> SparkleSpec:
        if isinstance(raw, SparkleSpec):
            return raw
        payload = {"url": raw} if isinstance(raw, str) else raw
        try:
            return SparkleSpec.model_validate(payload)
        except ValidationError as exc:
            raise EquipError(format_validation_error(exc, context)) from exc

    def resolve(self, config: SparkleSpec, env: Environment) -> ResolvedArtifact:
        feed_url = resolve_arch_value(
            config.url, env.arch, arch_map=config.arch_map, context="sparkle.url"
        )
        asset_glob = (
            resolve_arch_value(
                config.asset,
                env.arch,
                arch_map=config.arch_map,
                context="sparkle.asset",
            )
            if config.asset is not None
            else None
        )
        xml_text = env.fetch_text(feed_url, {})
        return parse_sparkle_feed(
            xml_text,
            asset_glob=asset_glob,
            explicit_format=config.format,
        )


# ---------------------------------------------------------------------------
# Direct URL
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DirectUrlConfig:
    """Direct download settings, with archive format taken from the darwin section."""

    url: ArchOrString
    arch_map: ArchMap | None = None
    format: ArchiveFormat | None = None


class DirectUrlSourceResolver:
    key = "url"

    def parse(
        self,
        raw: Any,
        context: str,
        *,
        explicit_format: ArchiveFormat | None = None,
    ) -> DirectUrlConfig:
        if isinstance(raw, DirectUrlConfig):
            if explicit_format is not None and raw.format not in (
                None,
                explicit_format,
            ):
                raise EquipError(f"{context}: conflicting archive format values.")
            if raw.format is None and explicit_format is not None:
                return DirectUrlConfig(
                    url=raw.url,
                    arch_map=raw.arch_map,
                    format=explicit_format,
                )
            return raw
        if isinstance(raw, UrlSpec):
            return DirectUrlConfig(
                url=raw.url,
                arch_map=raw.arch_map,
                format=explicit_format,
            )
        if (
            isinstance(raw, Mapping)
            and "format" in raw
            and not set(raw) <= set(SUPPORTED_ARCHES)
        ):
            raise EquipError(
                f"{context}: move 'format' beside 'url' on the darwin section."
            )
        if isinstance(raw, (str, ArchMap)):
            payload: Any = {"url": raw}
        elif isinstance(raw, Mapping) and raw and set(raw) <= set(SUPPORTED_ARCHES):
            # Support shorthand arch table: url = { arm64 = "...", x86_64 = "..." }
            payload = {"url": raw}
        else:
            payload = raw
        try:
            spec = UrlSpec.model_validate(payload)
        except ValidationError as exc:
            raise EquipError(format_validation_error(exc, context)) from exc
        return DirectUrlConfig(
            url=spec.url,
            arch_map=spec.arch_map,
            format=explicit_format,
        )

    def resolve(self, config: DirectUrlConfig, env: Environment) -> ResolvedArtifact:
        resolved_url = resolve_arch_value(
            config.url, env.arch, arch_map=config.arch_map, context="url"
        )
        return ResolvedArtifact(
            url=resolved_url,
            archive_format=infer_archive_format(resolved_url, config.format),
        )


# ---------------------------------------------------------------------------
# GitHub Releases
# ---------------------------------------------------------------------------


class GitHubSourceResolver:
    key = "github"

    def parse(self, raw: Any, context: str) -> GitHubSpec:
        if isinstance(raw, GitHubSpec):
            return raw
        try:
            return GitHubSpec.model_validate(raw)
        except ValidationError as exc:
            raise EquipError(format_validation_error(exc, context)) from exc

    def resolve(self, config: GitHubSpec, env: Environment) -> ResolvedArtifact:
        headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
        token = env.env.get("GITHUB_TOKEN") or env.env.get("GH_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"

        api_url = f"https://api.github.com/repos/{config.repo}/releases/latest"
        body = env.fetch_text(api_url, headers)
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise EquipError(
                f"Invalid JSON from GitHub releases API for '{config.repo}': {exc}"
            ) from exc

        if not isinstance(payload, dict):
            raise EquipError(f"Unexpected GitHub releases payload for '{config.repo}'.")

        tag = payload.get("tag_name")
        version = tag.lstrip("v") if isinstance(tag, str) and tag.strip() else None
        assets = payload.get("assets")
        if not isinstance(assets, list):
            raise EquipError(f"GitHub release for '{config.repo}' contains no assets.")

        asset_glob = resolve_arch_value(
            config.asset, env.arch, arch_map=config.arch_map, context="github.asset"
        )
        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = asset.get("name")
            download_url = asset.get("browser_download_url")
            if (
                isinstance(name, str)
                and isinstance(download_url, str)
                and fnmatch.fnmatch(name, asset_glob)
            ):
                return ResolvedArtifact(
                    url=download_url,
                    archive_format=infer_archive_format(download_url, config.format),
                    version=version,
                )

        raise EquipError(
            f"No asset matching '{asset_glob}' found in latest GitHub release "
            f"for '{config.repo}'."
        )


# ---------------------------------------------------------------------------
# Declarative JSON API source
# ---------------------------------------------------------------------------


def _extract_json_path(payload: Any, dot_path: str, context: str) -> str:
    current: Any = payload
    for segment in dot_path.split("."):
        if isinstance(current, Mapping) and segment in current:
            current = current[segment]
        elif isinstance(current, list) and segment.isdigit():
            idx = int(segment)
            if idx < len(current):
                current = current[idx]
            else:
                raise EquipError(
                    f"{context}: index {idx} out of range while resolving '{dot_path}'."
                )
        else:
            raise EquipError(
                f"{context}: path '{dot_path}' not found at segment '{segment}'."
            )
    if not isinstance(current, str) or not current.strip():
        raise EquipError(
            f"{context}: path '{dot_path}' did not resolve to a non-empty string."
        )
    return current.strip()


class JsonSourceResolver:
    """Resolve download URL (and optional version) from a JSON metadata endpoint."""

    key = "json"

    def parse(self, raw: Any, context: str) -> JsonSpec:
        if isinstance(raw, JsonSpec):
            return raw
        try:
            return JsonSpec.model_validate(raw)
        except ValidationError as exc:
            raise EquipError(format_validation_error(exc, context)) from exc

    def resolve(self, config: JsonSpec, env: Environment) -> ResolvedArtifact:
        api_url = resolve_arch_value(
            config.url, env.arch, arch_map=config.arch_map, context="json.url"
        )
        body = env.fetch_text(api_url, {"Accept": "application/json"})
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise EquipError(f"Invalid JSON from '{api_url}': {exc}") from exc

        version: str | None = None
        if config.version_path is not None:
            v_path = resolve_arch_value(
                config.version_path,
                env.arch,
                arch_map=config.arch_map,
                context="json.version_path",
            )
            version = _extract_json_path(payload, v_path, "json.version_path").lstrip(
                "v"
            )

        if config.url_path is not None:
            u_path = resolve_arch_value(
                config.url_path,
                env.arch,
                arch_map=config.arch_map,
                context="json.url_path",
            )
            download_url = _extract_json_path(payload, u_path, "json.url_path")
        else:
            assert config.url_template is not None and version is not None
            template = resolve_arch_value(
                config.url_template,
                env.arch,
                arch_map=config.arch_map,
                context="json.url_template",
            )
            download_url = template.replace("{version}", version)

        return ResolvedArtifact(
            url=download_url,
            archive_format=infer_archive_format(download_url, config.format),
            version=version,
        )


class SourceRegistry:
    """Registry mapping TOML source keys to SourceResolver implementations."""

    def __init__(self, resolvers: tuple[SourceResolver[Any], ...]) -> None:
        self._by_key: dict[str, SourceResolver[Any]] = {
            resolver.key: resolver for resolver in resolvers
        }

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(self._by_key)

    def parse(
        self,
        raw_platform: Mapping[str, Any],
        context: str,
    ) -> BoundSource[Any] | None:
        present = [key for key in self._by_key if key in raw_platform]
        if not present:
            return None
        if len(present) > 1:
            raise EquipError(
                f"{context}: multiple direct sources defined: {', '.join(present)}."
            )
        key = present[0]
        resolver = self._by_key[key]
        source_context = f"{context}.{key}"
        if isinstance(resolver, DirectUrlSourceResolver):
            config = resolver.parse(
                raw_platform[key],
                source_context,
                explicit_format=_coerce_archive_format(
                    raw_platform.get("format"),
                    f"{context}.format",
                ),
            )
        else:
            config = resolver.parse(raw_platform[key], source_context)
        return BoundSource(resolver=resolver, config=config)


DEFAULT_SOURCE_REGISTRY = SourceRegistry(
    (
        SparkleSourceResolver(),
        DirectUrlSourceResolver(),
        GitHubSourceResolver(),
        JsonSourceResolver(),
    )
)

__all__ = [
    "ARCHIVE_FORMATS",
    "DEFAULT_SOURCE_REGISTRY",
    "ArchMap",
    "ArchOrString",
    "ArchiveFormat",
    "BoundSource",
    "DirectUrlConfig",
    "DirectUrlSourceResolver",
    "GitHubSourceResolver",
    "GitHubSpec",
    "JsonSourceResolver",
    "JsonSpec",
    "ResolvedArtifact",
    "SourceRegistry",
    "SourceResolver",
    "SparkleSourceResolver",
    "SparkleSpec",
    "UrlSpec",
    "infer_archive_format",
    "parse_sparkle_feed",
    "resolve_arch_value",
]
