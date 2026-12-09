"""Canonical tomlkit-powered TOML formatter for equip package definitions."""

from __future__ import annotations

import posixpath
import tomllib
import urllib.parse
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import tomlkit
from tomlkit.container import Container
from tomlkit.exceptions import TOMLKitError
from tomlkit.items import Array, InlineTable, Item, Table, Trivia

from equip.errors import EquipError
from equip.spec.darwin import ARCHIVE_FORMATS

_TOP_KEY_ORDER = ("name", "description", "auto_updates")
_PLATFORM_ORDER = ("darwin", "linux", "windows")
_DARWIN_SOURCE_KEYS = ("sparkle", "url", "github", "json")
_DARWIN_SCALAR_ORDER = (
    "recommended",
    "app",
    "pkg",
    "sparkle",
    "url",
    "format",
    "github",
    "json",
    "auto_updates",
    "brew",
    "cask",
    "manpages",
)
_CLI_KEY_ORDER = ("mode", "target", "args")
_SOURCE_KEY_ORDER = (
    "url",
    "repo",
    "asset",
    "arch_map",
    "url_path",
    "version_path",
    "url_template",
    "format",
    "arm64",
    "x86_64",
)
_APT_REPO_KEY_ORDER = (
    "name",
    "ppa",
    "uri",
    "key",
    "fingerprint",
    "suites",
    "components",
    "pin",
    "debconf",
)
_DEB_KEY_ORDER = ("package", "url")
_SCRIPT_KEY_ORDER = ("url", "check", "args", "interpreter", "privileged")
_SNAP_KEY_ORDER = ("package", "channel", "classic")
_RPM_REPO_KEY_ORDER = (
    "name",
    "title",
    "baseurl",
    "gpgkey",
    "gpgcheck",
    "repo_gpgcheck",
    "priority",
)


def _ordered_keys(
    mapping: Mapping[str, Any],
    preferred: Sequence[str] = (),
    *,
    sort_remaining: bool = True,
) -> list[str]:
    ordered = [k for k in preferred if k in mapping]
    remaining = [k for k in mapping if k not in ordered]
    if sort_remaining:
        remaining.sort()
    return ordered + remaining


def _pad_inline_table(table: InlineTable) -> None:
    """Render `{ key = value }` rather than `{key = value}`."""
    items = [item for key, item in table.value.body if key is not None]
    if not items:
        return
    items[0].trivia.indent = " "
    items[-1].trivia.trail = " "


def _use_two_space_indent(arr: Array) -> None:
    """tomlkit indents multiline array elements by four spaces."""
    render = arr.as_string

    def as_string() -> str:
        return "\n".join(
            f"  {line[4:]}" if line.startswith("    ") else line
            for line in render().split("\n")
        )

    arr.as_string = as_string  # type: ignore[method-assign]


def _to_toml_item(
    value: Any,
    *,
    inline_order: Sequence[str] = (),
    multiline_list: bool = False,
    pad_inline: bool = True,
) -> Item:
    if isinstance(value, Mapping):
        tbl: InlineTable = tomlkit.inline_table()
        for k in _ordered_keys(value, inline_order):
            tbl[k] = _to_toml_item(value[k], pad_inline=pad_inline)
        if pad_inline:
            _pad_inline_table(tbl)
        return tbl
    if isinstance(value, list):
        arr: Array = tomlkit.array()
        multiline = multiline_list and len(value) > 1
        if multiline:
            arr.multiline(True)
        for item in value:
            arr.append(_to_toml_item(item, pad_inline=False))
        if multiline and all(not isinstance(item, (Mapping, list)) for item in value):
            _use_two_space_indent(arr)
        return arr
    return tomlkit.item(value)


def _is_compact_darwin_source(key: str, value: Any) -> bool:
    if not isinstance(value, Mapping):
        return True
    if key == "url":
        return len(value) <= 2 and not any(
            isinstance(v, Mapping) for v in value.values()
        )
    return False


def _is_compact_linux_entry(key: str, value: Any) -> bool:
    if not isinstance(value, Mapping):
        return True
    if key == "snap":
        return True
    return key == "apt" and set(value) <= {"package"}


def _build_table(
    mapping: Mapping[str, Any],
    preferred: Sequence[str] = (),
    *,
    sort_remaining: bool = True,
    parent_key: str = "",
) -> Table:
    table = tomlkit.table()
    nested: list[tuple[str, Mapping[str, Any]]] = []

    for key in _ordered_keys(mapping, preferred, sort_remaining=sort_remaining):
        value = mapping[key]
        if isinstance(value, Mapping) and key != "arch_map":
            nested.append((key, value))
            continue
        table[key] = _to_toml_item(
            value,
            inline_order=("arm64", "x86_64") if key == "arch_map" else (),
            multiline_list=key == "pin" and isinstance(value, list) and len(value) > 1,
        )

    for key, sub in nested:
        if key == "repo" and parent_key == "linux.apt":
            sub_preferred = _APT_REPO_KEY_ORDER
        elif key == "repo" and parent_key == "linux.dnf":
            sub_preferred = _RPM_REPO_KEY_ORDER
        else:
            sub_preferred = ()
        table[key] = _build_table(
            sub,
            sub_preferred,
            parent_key=f"{parent_key}.{key}" if parent_key else key,
        )

    return table


def _build_darwin_table(section: Mapping[str, Any]) -> Table:
    scalars: list[tuple[str, Any]] = []
    structured_sources: list[tuple[str, Mapping[str, Any]]] = []

    for key in _ordered_keys(section, _DARWIN_SCALAR_ORDER):
        if key in ("cli", "completions"):
            continue
        value = section[key]
        if key in _DARWIN_SOURCE_KEYS and not _is_compact_darwin_source(key, value):
            assert isinstance(value, Mapping)
            structured_sources.append((key, value))
            continue
        scalars.append((key, value))

    table = tomlkit.table(is_super_table=not scalars)
    for key, value in scalars:
        inline_order = _SOURCE_KEY_ORDER if key in _DARWIN_SOURCE_KEYS else ()
        table[key] = _to_toml_item(
            value,
            inline_order=inline_order,
            multiline_list=(key == "manpages"),
        )

    for key, sub in structured_sources:
        table[key] = _build_table(sub, _SOURCE_KEY_ORDER, parent_key=f"darwin.{key}")

    raw_cli = section.get("cli")
    if isinstance(raw_cli, Mapping) and raw_cli:
        cli_super = tomlkit.table(is_super_table=True)
        for cmd_name in sorted(raw_cli):
            cmd_spec = raw_cli[cmd_name]
            if isinstance(cmd_spec, Mapping):
                cli_super[cmd_name] = _build_table(
                    cmd_spec, _CLI_KEY_ORDER, parent_key=f"darwin.cli.{cmd_name}"
                )
        table["cli"] = cli_super

    raw_completions = section.get("completions")
    if isinstance(raw_completions, Mapping) and raw_completions:
        comp_table = tomlkit.table()
        for shell in sorted(raw_completions):
            comp_table[shell] = _to_toml_item(
                raw_completions[shell],
                multiline_list=True,
            )
        table["completions"] = comp_table

    return table


def _build_linux_table(section: Mapping[str, Any]) -> Table:
    scalars: list[tuple[str, Any]] = []
    subtables: list[tuple[str, Mapping[str, Any]]] = []

    for key in _ordered_keys(
        section, ("recommended", "auto_updates"), sort_remaining=True
    ):
        value = section[key]
        if _is_compact_linux_entry(key, value):
            scalars.append((key, value))
        else:
            assert isinstance(value, Mapping)
            subtables.append((key, value))

    table = tomlkit.table(is_super_table=not scalars)
    for key, value in scalars:
        inline_order = _SNAP_KEY_ORDER if key == "snap" else ()
        table[key] = _to_toml_item(value, inline_order=inline_order)

    preferred_by_key: dict[str, Sequence[str]] = {
        "apt": ("package", "repo"),
        "deb": _DEB_KEY_ORDER,
        "dnf": ("package", "repo"),
        "rpm": ("package", "url"),
        "script": _SCRIPT_KEY_ORDER,
    }
    for key, sub in subtables:
        table[key] = _build_table(
            sub,
            preferred_by_key.get(key, ()),
            parent_key=f"linux.{key}",
        )

    return table


def _extract_leading_comments(raw_text: str) -> list[str]:
    """Preserve header comments appearing before the first TOML statement."""
    comments: list[str] = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped:
            if comments:
                comments.append("")
            continue
        if stripped.startswith("#"):
            comments.append(line.rstrip())
            continue
        break
    while comments and not comments[-1]:
        comments.pop()
    return comments


def _normalize_spacing(text: str) -> str:
    """Normalize blank lines between top-level blocks and ensure trailing newline."""
    lines = [line.rstrip() for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if not line:
            if out and out[-1] != "":
                out.append("")
            continue
        if line.startswith("[") and out and out[-1] != "":
            out.append("")
        out.append(line)
    while out and out[-1] == "":
        out.pop()
    return "\n".join(out) + "\n"


def _copy_inline_comments(source: Container, target: Container) -> None:
    """Preserve end-of-line comments on matching keys when reordering."""
    for key, item in target.body:
        if key is None:
            continue
        raw_key = key.key
        if raw_key not in source:
            continue
        src_item = source.item(raw_key)
        if isinstance(item, Table) and isinstance(src_item, Table):
            _copy_inline_comments(src_item.value, item.value)
        elif (
            isinstance(src_item, Item)
            and isinstance(src_item.trivia, Trivia)
            and src_item.trivia.comment
        ):
            item.trivia.comment_ws = src_item.trivia.comment_ws or "  "
            item.trivia.comment = src_item.trivia.comment


def _implied_archive_format(url: str) -> str | None:
    """Return dmg, zip, or pkg when the URL path suffix already names that archive."""
    name = posixpath.basename(urllib.parse.urlparse(url).path).lower()
    for suffix in ARCHIVE_FORMATS:
        if name.endswith(f".{suffix}"):
            return suffix
    return None


def _download_urls(url_value: Any) -> list[str] | None:
    """Collect concrete download URLs from a string, arch table, or url spec table."""
    if isinstance(url_value, str):
        return [url_value]
    if not isinstance(url_value, Mapping):
        return None
    keys = set(url_value)
    if (
        keys
        and keys <= {"arm64", "x86_64"}
        and all(isinstance(item, str) for item in url_value.values())
    ):
        return [item for item in url_value.values() if isinstance(item, str)]
    inner = url_value.get("url")
    if inner is None:
        return None
    return _download_urls(inner)


def _format_is_redundant(url_value: Any, explicit: Any) -> bool:
    """True when every download URL suffix already implies the explicit format."""
    if not isinstance(explicit, str):
        return False
    urls = _download_urls(url_value)
    if not urls:
        return False
    return all(_implied_archive_format(url) == explicit for url in urls)


def _merge_section_format(section: dict[str, Any], value: Any, *, context: str) -> None:
    existing = section.get("format")
    if existing is not None and existing != value:
        raise EquipError(
            f"{context}: darwin 'format' conflicts with 'format' inside the url table."
        )
    section["format"] = value


def _canonicalize_darwin(section: Mapping[str, Any], *, context: str) -> dict[str, Any]:
    """Move format out of a url table and omit it when the URL suffix already implies it."""
    result = dict(section)
    url = result.get("url")
    if isinstance(url, Mapping) and "url" in url:
        nested = dict(url)
        if "format" in nested:
            _merge_section_format(result, nested.pop("format"), context=context)
        if set(nested) == {"url"}:
            result["url"] = nested["url"]
        else:
            result["url"] = nested
    explicit = result.get("format")
    if explicit is not None and _format_is_redundant(result.get("url"), explicit):
        del result["format"]
    return result


def _canonicalize_package(data: dict[str, Any], *, context: str) -> dict[str, Any]:
    darwin = data.get("darwin")
    if not isinstance(darwin, dict):
        return data
    canonical = dict(data)
    canonical["darwin"] = _canonicalize_darwin(darwin, context=context)
    return canonical


def format_package_toml(raw_text: str, *, context: str = "<input>") -> str:
    """Format a package definition TOML into canonical equip layout."""
    try:
        parsed_ast = tomlkit.parse(raw_text)
        parsed = tomllib.loads(raw_text)
    except (TOMLKitError, tomllib.TOMLDecodeError) as exc:
        raise EquipError(f"Cannot format invalid TOML in {context}: {exc}") from exc

    data = _canonicalize_package(parsed, context=context)

    doc = tomlkit.document()

    leading_comments = _extract_leading_comments(raw_text)
    if leading_comments:
        for line in leading_comments:
            if line:
                doc.add(tomlkit.comment(line.lstrip("#").lstrip()))
            else:
                doc.add(tomlkit.nl())
        doc.add(tomlkit.nl())

    has_top_keys = False
    for key in _ordered_keys(data, _TOP_KEY_ORDER):
        if key in _PLATFORM_ORDER:
            continue
        doc[key] = _to_toml_item(data[key])
        has_top_keys = True

    if has_top_keys:
        doc.add(tomlkit.nl())

    for os_name in _PLATFORM_ORDER:
        section = data.get(os_name)
        if not isinstance(section, Mapping):
            continue
        if os_name == "darwin":
            doc[os_name] = _build_darwin_table(section)
        elif os_name == "linux":
            doc[os_name] = _build_linux_table(section)
        else:
            doc[os_name] = _build_table(
                section,
                ("recommended", "auto_updates"),
                sort_remaining=True,
                parent_key=os_name,
            )

    _copy_inline_comments(parsed_ast, doc)
    formatted = _normalize_spacing(tomlkit.dumps(doc))

    # Formatting may flatten a url table, then must match that canonical data.
    try:
        reparsed = tomllib.loads(formatted)
    except tomllib.TOMLDecodeError as exc:
        raise EquipError(
            f"Internal formatter produced invalid TOML for {context}: {exc}"
        ) from exc
    if reparsed != data:
        raise EquipError(
            f"Internal formatter round-trip mismatch for {context}; refusing to write."
        )

    return formatted


def format_package_file(path: Path, *, write: bool = False) -> bool:
    """Return True if path differs from canonical format; optionally rewrite in place."""
    original = path.read_text(encoding="utf-8")
    formatted = format_package_toml(original, context=path.name)
    changed = formatted != original
    if changed and write:
        path.write_text(formatted, encoding="utf-8")
    return changed
