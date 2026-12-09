"""Windows Package Manager (WinGet) provider."""

from __future__ import annotations

from collections.abc import Sequence

from equip.observation import InstallStatus
from equip.providers.base import SimpleNativeProvider
from equip.runtime import Environment

# APPINSTALLER_CLI_ERROR_NO_APPLICATIONS_FOUND, as unsigned and signed HRESULT.
_NO_APPLICATIONS_FOUND = 0x8A150014


def _parse_winget_list(stdout: str, package_id: str) -> InstallStatus:
    """Match an exact winget package ID token on tabular output rows."""
    target = package_id.lower()
    in_table = False
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if set(line) <= {"-"} and len(line) >= 3:
            in_table = True
            continue
        if not in_table:
            continue
        tokens = line.split()
        for index, token in enumerate(tokens):
            if token.lower() == target:
                version = tokens[index + 1] if index + 1 < len(tokens) else None
                return InstallStatus(
                    installed=True,
                    version=version,
                    provider_name="winget",
                )
    return InstallStatus(installed=False, provider_name="winget")


class WingetProvider(SimpleNativeProvider):
    name = "winget"
    oses = ("windows",)
    executable = "winget"
    requires_privilege = False

    def status(self, spec: str, env: Environment) -> InstallStatus:
        output = env.run_checked(
            ["winget", "list", "--exact", "--id", spec],
            "Query WinGet",
            accepted=(0, _NO_APPLICATIONS_FOUND, _NO_APPLICATIONS_FOUND - 2**32),
        )
        return _parse_winget_list(output, spec)

    def install_argv(self, spec: str) -> Sequence[str]:
        return [
            "winget",
            "install",
            "--exact",
            "--id",
            spec,
            "--accept-package-agreements",
            "--accept-source-agreements",
        ]

    def update_argv(self, spec: str) -> Sequence[str]:
        return [
            "winget",
            "upgrade",
            "--exact",
            "--id",
            spec,
            "--accept-package-agreements",
            "--accept-source-agreements",
        ]
