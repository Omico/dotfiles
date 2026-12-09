"""Windows fields for a package TOML document."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, StrictBool

from equip.spec.common import NativeEntry, _StrictModel


class WindowsSpec(_StrictModel):
    """Windows installation backends."""

    auto_updates: StrictBool | None = Field(
        default=None,
        description="Override top-level auto_updates for Windows.",
    )
    recommended: Literal["winget"] | None = Field(
        default=None,
        description="Declared provider to prefer for a fresh installation.",
    )
    winget: NativeEntry = Field(
        description="Package name in WinGet.",
    )
