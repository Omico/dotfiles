"""Plan and apply package operations, including explicit adoption."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal

from equip.catalog.models import (
    ManifestEntry,
    Package,
)
from equip.errors import EquipError
from equip.observation import InstallStatus
from equip.ownership import managed_package, record_installation
from equip.plan import (
    ActionOutcome,
    ExecutionPlan,
    PlanCommand,
    PlanItem,
    StatusOutcome,
)
from equip.providers.registry import ProviderRegistry, default_provider_registry
from equip.runtime import Environment, OsName


def select_packages(
    catalog: Mapping[str, Package],
    os_name: OsName,
    *,
    explicit_ids: Sequence[str] = (),
    manifest: Mapping[str, ManifestEntry] | None = None,
    require_manifest: bool = False,
) -> list[Package]:
    """Select target packages for the active OS from explicit args, manifest, or catalog."""
    if explicit_ids:
        selected: list[Package] = []
        for package_id in explicit_ids:
            pkg = catalog.get(package_id)
            if pkg is None:
                raise EquipError(f"Unknown package: {package_id}")
            if not pkg.supports_os(os_name):
                raise EquipError(
                    f"Package '{package_id}' is not supported on {os_name}."
                )
            selected.append(pkg)
        return selected

    if manifest is not None:
        selected = []
        for package_id, entry in manifest.items():
            if not entry.applies_to(os_name):
                continue
            pkg = catalog.get(package_id)
            if pkg is None:
                raise EquipError(f"Manifest references unknown package: {package_id}")
            if not pkg.supports_os(os_name):
                continue
            selected.append(pkg)
        return selected

    if require_manifest:
        raise EquipError(
            "No manifest file found. Pass --manifest <path> or create equip/equip.toml."
        )

    return [pkg for pkg in catalog.values() if pkg.supports_os(os_name)]


class EquipEngine:
    """Computes pure ExecutionPlans via batch probing and applies them cleanly."""

    def __init__(
        self,
        env: Environment,
        registry: ProviderRegistry | None = None,
    ) -> None:
        self.env = env
        self.registry = (
            registry if registry is not None else default_provider_registry()
        )

    def list(self, packages: Sequence[Package]) -> list[StatusOutcome]:
        probed = self.registry.probe_batch(packages, self.env)
        outcomes: list[StatusOutcome] = []
        for pkg in packages:
            entry = probed[pkg.package_id]
            if isinstance(entry, EquipError):
                outcomes.append(
                    StatusOutcome(
                        package_id=pkg.package_id,
                        state="unavailable",
                        error=str(entry),
                    )
                )
                continue
            _, _, status = entry
            outcomes.append(
                StatusOutcome(
                    package_id=pkg.package_id,
                    state="installed" if status.installed else "missing",
                    version=status.version if status.installed else None,
                    needs_repair=status.installed and status.needs_repair,
                )
            )
        return outcomes

    def plan(
        self,
        command: PlanCommand,
        packages: Sequence[Package],
        *,
        report_unmanaged: bool = True,
    ) -> ExecutionPlan:
        """Compute an inspectable ExecutionPlan without mutating host state."""
        receipt_errors: dict[str, EquipError] = {}
        if command == "update":
            targets = []
            for pkg in packages:
                try:
                    managed = managed_package(self.env, pkg)
                except EquipError as exc:
                    receipt_errors[pkg.package_id] = exc
                    continue
                if managed is not None:
                    targets.append(managed)
            probed = self.registry.probe_batch(targets, self.env)
            probed.update(receipt_errors)
        else:
            probed = self.registry.probe_batch(packages, self.env)
        items: list[PlanItem] = []

        for pkg in packages:
            if command == "update" and pkg.package_id not in probed:
                if not report_unmanaged:
                    continue
                items.append(
                    PlanItem(
                        package_id=pkg.package_id, action="skip", detail="not managed"
                    )
                )
                continue
            entry = probed[pkg.package_id]
            if isinstance(entry, EquipError):
                items.append(
                    PlanItem(
                        package_id=pkg.package_id,
                        action="failed",
                        error=str(entry),
                    )
                )
                continue

            provider, spec, status = entry
            if command == "adopt":
                if not status.installed:
                    items.append(
                        PlanItem(
                            package_id=pkg.package_id,
                            action="failed",
                            error="not installed",
                        )
                    )
                else:
                    items.append(
                        PlanItem(
                            package_id=pkg.package_id,
                            action="adopt",
                            provider_name=provider.name,
                            spec=spec,
                            current=status,
                            detail=provider.name,
                        )
                    )
            elif command in ("install", "sync"):
                if status.installed:
                    if status.needs_repair:
                        items.append(
                            PlanItem(
                                package_id=pkg.package_id,
                                action="repair",
                                provider_name=provider.name,
                                spec=spec,
                                current=status,
                                detail=status.version,
                                requires_privilege=False,
                            )
                        )
                    else:
                        items.append(
                            PlanItem(
                                package_id=pkg.package_id,
                                action="already_installed",
                                provider_name=provider.name,
                                current=status,
                                detail=status.version,
                            )
                        )
                else:
                    items.append(
                        PlanItem(
                            package_id=pkg.package_id,
                            action="install",
                            provider_name=provider.name,
                            spec=spec,
                            current=status,
                            detail=provider.name,
                            requires_privilege=provider.requires_privilege,
                        )
                    )
            else:
                if not status.installed:
                    items.append(
                        PlanItem(
                            package_id=pkg.package_id,
                            action="skip",
                            provider_name=provider.name,
                            current=status,
                            detail="not installed",
                        )
                    )
                elif pkg.auto_updates_for(self.env.os_name):
                    items.append(
                        PlanItem(
                            package_id=pkg.package_id,
                            action="skip",
                            provider_name=provider.name,
                            current=status,
                            detail="auto-updates",
                        )
                    )
                else:
                    items.append(
                        PlanItem(
                            package_id=pkg.package_id,
                            action="update",
                            provider_name=provider.name,
                            spec=spec,
                            current=status,
                            detail=status.version,
                            requires_privilege=provider.requires_privilege,
                        )
                    )

        return ExecutionPlan(command=command, items=tuple(items))

    def _record_managed(
        self,
        package_id: str,
        provider_name: str,
        spec: Any,
        state: Literal["adopted", "installed"],
        detail: str | None,
    ) -> ActionOutcome:
        try:
            record_installation(self.env, package_id, provider_name, spec)
        except EquipError as exc:
            message = str(exc)
            if state == "installed":
                message = f"Installed but not managed. {message}"
            return ActionOutcome(package_id=package_id, state="failed", error=message)
        return ActionOutcome(package_id=package_id, state=state, detail=detail)

    def apply(self, plan: ExecutionPlan) -> list[ActionOutcome]:
        """Execute a computed ExecutionPlan using provider-level batching."""
        if plan.requires_privilege:
            self.env.preflight_privilege()

        outcomes_by_id: dict[str, ActionOutcome] = {}

        install_groups: dict[str, dict[str, Any]] = {}
        repair_groups: dict[str, list[PlanItem]] = {}
        update_groups: dict[str, dict[str, tuple[Any, InstallStatus]]] = {}

        for item in plan.items:
            if item.action == "adopt" and item.provider_name is not None:
                outcomes_by_id[item.package_id] = self._record_managed(
                    item.package_id,
                    item.provider_name,
                    item.spec,
                    "adopted",
                    item.provider_name,
                )
            elif item.action == "failed":
                outcomes_by_id[item.package_id] = ActionOutcome(
                    package_id=item.package_id,
                    state="failed",
                    error=item.error,
                )
            elif item.action == "already_installed":
                outcomes_by_id[item.package_id] = ActionOutcome(
                    package_id=item.package_id,
                    state="already_installed",
                    detail=item.detail,
                )
            elif item.action == "skip":
                outcomes_by_id[item.package_id] = ActionOutcome(
                    package_id=item.package_id,
                    state="skipped",
                    detail=item.detail,
                )
            elif item.action == "install" and item.provider_name is not None:
                install_groups.setdefault(item.provider_name, {})[item.package_id] = (
                    item.spec
                )
            elif item.action == "repair" and item.provider_name is not None:
                repair_groups.setdefault(item.provider_name, []).append(item)
            elif (
                item.action == "update"
                and item.provider_name is not None
                and item.current is not None
            ):
                update_groups.setdefault(item.provider_name, {})[item.package_id] = (
                    item.spec,
                    item.current,
                )

        # Execute installs grouped by provider (1 prepare + 1 batch install per provider).
        for provider_name, specs in install_groups.items():
            provider = self.registry.get(provider_name)
            try:
                provider.prepare(specs, self.env, action="install")
                results = provider.install_many(specs, self.env)
            except EquipError as exc:
                for pkg_id in specs:
                    outcomes_by_id[pkg_id] = ActionOutcome(
                        package_id=pkg_id,
                        state="failed",
                        error=str(exc),
                    )
            else:
                for pkg_id, (state, detail) in results.items():
                    if state == "installed":
                        outcomes_by_id[pkg_id] = self._record_managed(
                            pkg_id, provider_name, specs[pkg_id], state, detail
                        )
                        continue
                    outcomes_by_id[pkg_id] = ActionOutcome(
                        package_id=pkg_id,
                        state=state,
                        detail=detail,
                        error=detail if state == "failed" else None,
                    )

        # Execute integration drift repairs.
        for provider_name, repair_items in repair_groups.items():
            provider = self.registry.get(provider_name)
            for item in repair_items:
                assert item.current is not None
                try:
                    state, detail = provider.repair(item.spec, item.current, self.env)
                except EquipError as exc:
                    outcomes_by_id[item.package_id] = ActionOutcome(
                        package_id=item.package_id,
                        state="failed",
                        error=str(exc),
                    )
                else:
                    outcomes_by_id[item.package_id] = ActionOutcome(
                        package_id=item.package_id,
                        state=state,
                        detail=detail,
                    )

        # Execute updates grouped by provider.
        for provider_name, spec_pairs in update_groups.items():
            provider = self.registry.get(provider_name)
            raw_specs = {pkg_id: spec for pkg_id, (spec, _) in spec_pairs.items()}
            try:
                provider.prepare(raw_specs, self.env, action="update")
                results = provider.update_many(spec_pairs, self.env)
            except EquipError as exc:
                for pkg_id in spec_pairs:
                    outcomes_by_id[pkg_id] = ActionOutcome(
                        package_id=pkg_id,
                        state="failed",
                        error=str(exc),
                    )
            else:
                for pkg_id, (state, detail) in results.items():
                    outcomes_by_id[pkg_id] = ActionOutcome(
                        package_id=pkg_id,
                        state=state,
                        detail=detail,
                    )

        return [outcomes_by_id[item.package_id] for item in plan.items]

    def install(self, packages: Sequence[Package]) -> list[ActionOutcome]:
        return self.apply(self.plan("install", packages))

    def sync(self, packages: Sequence[Package]) -> list[ActionOutcome]:
        """Converge by installing missing packages and repairing drifted integrations."""
        return self.apply(self.plan("sync", packages))

    def adopt(self, packages: Sequence[Package]) -> list[ActionOutcome]:
        return self.apply(self.plan("adopt", packages))

    def update(self, packages: Sequence[Package]) -> list[ActionOutcome]:
        return self.apply(self.plan("update", packages))
