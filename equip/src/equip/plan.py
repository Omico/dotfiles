"""Inspectable execution plan and per-package outcomes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from equip.observation import InstallStatus

StatusState = Literal["installed", "missing", "unavailable"]


@dataclass(frozen=True, slots=True)
class StatusOutcome:
    """Structured result of checking one package in `equip list`."""

    package_id: str
    state: StatusState
    version: str | None = None
    needs_repair: bool = False
    error: str | None = None


ActionState = Literal[
    "adopted",
    "already_installed",
    "installed",
    "repaired",
    "updated",
    "up_to_date",
    "skipped",
    "failed",
]


@dataclass(frozen=True, slots=True)
class ActionOutcome:
    """Structured result of mutating or skipping one package."""

    package_id: str
    state: ActionState
    detail: str | None = None
    error: str | None = None


PlanCommand = Literal["install", "sync", "adopt", "update"]
PlanAction = Literal[
    "adopt",
    "install",
    "repair",
    "update",
    "already_installed",
    "skip",
    "failed",
]


@dataclass(frozen=True, slots=True)
class PlanItem:
    """One package-level decision inside an ExecutionPlan."""

    package_id: str
    action: PlanAction
    provider_name: str | None = None
    spec: Any = None
    current: InstallStatus | None = None
    detail: str | None = None
    error: str | None = None
    requires_privilege: bool = False


@dataclass(frozen=True, slots=True)
class ExecutionPlan:
    """Pure inspectable plan computed before any host mutation occurs."""

    command: PlanCommand
    items: tuple[PlanItem, ...]

    @property
    def requires_privilege(self) -> bool:
        return any(
            item.requires_privilege and item.action in ("install", "update")
            for item in self.items
        )

    def has_mutations(self) -> bool:
        return any(
            item.action in ("install", "repair", "adopt", "update")
            for item in self.items
        )
