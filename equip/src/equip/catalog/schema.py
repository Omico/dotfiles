"""Draft 2020-12 JSON Schema generation from equip's canonical Pydantic models."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from pydantic.json_schema import GenerateJsonSchema, JsonSchemaValue
from pydantic_core import core_schema

from equip.catalog.documents import (
    ManifestDocument,
    PackageDocument,
)
from equip.spec.darwin import (
    DARWIN_DIRECT_SOURCE_DEPENDENT_KEYS,
    DARWIN_DIRECT_SOURCE_SCHEMA,
)

SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"
PACKAGE_SCHEMA_ID = (
    "https://raw.githubusercontent.com/Omico/dotfiles/main/"
    "equip/schemas/package.schema.json"
)
MANIFEST_SCHEMA_ID = (
    "https://raw.githubusercontent.com/Omico/dotfiles/main/"
    "equip/schemas/manifest.schema.json"
)


class _TomlJsonSchema(GenerateJsonSchema):
    """Generate Draft 2020-12 JSON Schema without TOML-invalid `null` branches."""

    schema_dialect = SCHEMA_DRAFT

    def nullable_schema(self, schema: core_schema.NullableSchema) -> JsonSchemaValue:
        # TOML has no null value; optional keys are expressed solely by omission from `required`.
        return self.generate_inner(schema["schema"])

    def default_schema(self, schema: core_schema.WithDefaultSchema) -> JsonSchemaValue:
        json_schema = super().default_schema(schema)
        if json_schema.get("default") is None and "default" in json_schema:
            json_schema.pop("default")
        return json_schema

    def field_title_should_be_set(self, schema: Any) -> bool:
        return False


def _generate_document_schema(
    model: type[BaseModel],
    schema_id: str,
) -> dict[str, Any]:
    raw = model.model_json_schema(
        by_alias=True,
        schema_generator=_TomlJsonSchema,
    )
    ordered: dict[str, Any] = {
        "$schema": SCHEMA_DRAFT,
        "$id": schema_id,
    }
    ordered.update(raw)
    return ordered


def build_package_schema() -> dict[str, Any]:
    """Build the JSON Schema for `equip/packages/*.toml` files."""
    schema = _generate_document_schema(PackageDocument, PACKAGE_SCHEMA_ID)
    defs: dict[str, Any] = dict(schema.get("$defs", {}))
    defs["DarwinDirectSource"] = DARWIN_DIRECT_SOURCE_SCHEMA
    darwin_spec = dict(defs["DarwinSpec"])
    dependent_schemas: dict[str, Any] = {
        key: {"$ref": "#/$defs/DarwinDirectSource"}
        for key in DARWIN_DIRECT_SOURCE_DEPENDENT_KEYS
    }
    dependent_schemas["format"] = {"required": ["url"]}
    darwin_spec["dependentSchemas"] = dependent_schemas
    defs["DarwinSpec"] = darwin_spec
    for name in ("DarwinSpec", "LinuxSpec"):
        platform = defs[name]
        providers = platform["properties"]["recommended"]["enum"]
        platform.setdefault("dependentSchemas", {})["recommended"] = {
            "oneOf": [
                {
                    "properties": {"recommended": {"const": provider}},
                    **(
                        {"$ref": "#/$defs/DarwinDirectSource"}
                        if provider == "darwin-app"
                        else {"required": [provider]}
                    ),
                }
                for provider in providers
            ]
        }
    schema["$defs"] = dict(sorted(defs.items()))
    return schema


def build_manifest_schema() -> dict[str, Any]:
    """Build the JSON Schema for `equip.toml` user manifest files."""
    return _generate_document_schema(ManifestDocument, MANIFEST_SCHEMA_ID)


def render_schema_json(schema: dict[str, Any]) -> str:
    return json.dumps(schema, indent=2, ensure_ascii=False) + "\n"


def default_schemas_dir() -> Path:
    """Return `equip/schemas` relative to the equip package source tree."""
    return Path(__file__).resolve().parents[3] / "schemas"


def write_schemas(schemas_dir: Path | None = None) -> list[Path]:
    """Write package.schema.json and manifest.schema.json to schemas_dir."""
    target_dir = default_schemas_dir() if schemas_dir is None else schemas_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    outputs = [
        (target_dir / "package.schema.json", build_package_schema()),
        (target_dir / "manifest.schema.json", build_manifest_schema()),
    ]
    written: list[Path] = []
    for path, schema in outputs:
        path.write_text(render_schema_json(schema), encoding="utf-8")
        written.append(path)
    return written
