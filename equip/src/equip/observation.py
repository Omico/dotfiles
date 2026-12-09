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

    def install_result(self) -> tuple[ProviderActionState, str | None]:
        if not self.installed:
            return ("failed", "Could not verify installation")
        return ("installed", self.version)


ProviderActionState = Literal[
    "failed",
    "installed",
    "repaired",
    "updated",
    "up_to_date",
    "skipped",
]
