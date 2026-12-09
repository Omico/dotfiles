"""Read /etc/os-release for package selection and APT repository suites."""

from __future__ import annotations

from dataclasses import dataclass

from equip.errors import EquipError
from equip.runtime import Environment

_DISTRO_ARGV = (
    "sh",
    "-c",
    (
        '. /etc/os-release && printf "%s\\n" "$VERSION_CODENAME" "$UBUNTU_CODENAME" "$ID"'
    ),
)


@dataclass(frozen=True, slots=True)
class Distro:
    """Distribution identity and repository suite names."""

    codename: str
    ubuntu_codename: str
    distro_id: str = ""

    def release_codename(self) -> str:
        """APT suite: UBUNTU_CODENAME when set, otherwise VERSION_CODENAME."""
        return self.ubuntu_codename or self.codename


def read_distro(env: Environment) -> Distro:
    result = env.run_capture(list(_DISTRO_ARGV))
    if result.returncode != 0:
        raise EquipError("Could not read /etc/os-release.")
    lines = result.stdout.splitlines()
    while len(lines) < 3:
        lines.append("")
    return Distro(
        codename=lines[0].strip().lower(),
        ubuntu_codename=lines[1].strip(),
        distro_id=lines[2].strip().lower(),
    )


def concrete_repo_url(url: str) -> str:
    """Return url unchanged. Reject a {token}. Leave $releasever for dnf."""
    if "{" in url:
        raise EquipError(f"Repository URL has an unknown token: {url}")
    return url
