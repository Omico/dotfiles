"""Installation state reported by a provider."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class InstallStatus:
    """Observed installation state reported by one provider."""

    installed: bool
    version: str | None = None
    provider_name: str | None = None
    needs_repair: bool = False


ProviderActionState = Literal[
    "installed",
    "repaired",
    "updated",
    "up_to_date",
    "skipped",
]
