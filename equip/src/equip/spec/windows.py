"""Windows fields for a package TOML document."""

from __future__ import annotations

from pydantic import Field, StrictBool

from equip.spec.common import NativeEntry, _StrictModel


class WindowsSpec(_StrictModel):
    """Windows installation backends."""

    auto_updates: StrictBool | None = Field(
        default=None,
        description="Override top-level auto_updates for Windows.",
    )
    winget: NativeEntry = Field(
        description="Package name in WinGet.",
    )
