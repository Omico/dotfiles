"""Normalized OS and CPU names shared by package documents and the host runtime."""

from __future__ import annotations

from typing import Literal

OsName = Literal["darwin", "linux", "windows"]
ArchName = Literal["arm64", "x86_64"]

SUPPORTED_OSES: tuple[OsName, ...] = ("darwin", "linux", "windows")
SUPPORTED_ARCHES: tuple[ArchName, ...] = ("arm64", "x86_64")
