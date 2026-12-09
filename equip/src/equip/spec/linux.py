"""Linux fields for a package TOML document."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)
from typing_extensions import TypeAliasType

from equip.errors import EquipError
from equip.platform import ArchName
from equip.spec.common import (
    ArchOrString,
    NonEmptyStr,
    StringOrList,
    _StrictModel,
    normalize_str_or_list,
)


def _validate_repo_name(value: str) -> str:
    if "/" in value:
        raise ValueError(f"invalid repository identifier: {value!r}")
    return value


RepoName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1),
    AfterValidator(_validate_repo_name),
]


def _single_line(value: str) -> str:
    if "\n" in value or "\r" in value:
        raise ValueError("must be a single line")
    return value


SingleLineStr = Annotated[NonEmptyStr, AfterValidator(_single_line)]

_PPA_PATTERN = re.compile(
    r"^(?:ppa:)?([A-Za-z0-9][A-Za-z0-9+._-]*)/([A-Za-z0-9][A-Za-z0-9+._-]*)$"
)


def _normalize_ppa(value: str) -> str:
    match = _PPA_PATTERN.fullmatch(value)
    if match is None:
        raise ValueError("ppa must be 'owner/archive', with an optional 'ppa:' prefix")
    return f"{match.group(1)}/{match.group(2)}"


PpaName = Annotated[SingleLineStr, AfterValidator(_normalize_ppa)]


class AptPinSpec(_StrictModel):
    """One stanza in an APT preferences file."""

    package: SingleLineStr = Field(
        description="Package: field, such as '*' or a package name."
    )
    pin: SingleLineStr = Field(
        description="Pin: field, such as 'origin packages.mozilla.org'."
    )
    priority: StrictInt = Field(
        description="Pin-Priority value. Negative values are allowed."
    )


class AptRepoSpec(_StrictModel):
    """DEB822 source, either a Launchpad PPA or an explicit URI and key."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        populate_by_name=True,
        json_schema_extra={
            "oneOf": [
                {"required": ["uri", "key"]},
                {"required": ["ppa"]},
            ],
        },
    )

    name: RepoName | None = Field(
        default=None,
        description="Keyring and .sources identifier (defaults to package name).",
    )
    ppa: PpaName | None = Field(
        default=None,
        description="Launchpad PPA as 'owner/archive'. A leading 'ppa:' prefix is accepted and removed.",
    )
    uri: NonEmptyStr | None = Field(
        default=None,
        description="APT repository base URI. Required unless ppa is set.",
    )
    key: NonEmptyStr | None = Field(
        default=None,
        description="URL to the signing key. Required unless ppa is set.",
    )
    fingerprint: NonEmptyStr | None = Field(
        default=None,
        description="Expected GPG key fingerprint. Compared case-insensitively after download. For a PPA, setting this skips the Launchpad lookup.",
    )
    suites: StringOrList | None = Field(
        default=None,
        description=(
            "DEB822 Suites. When omitted, the host release codename is used. "
            "Ubuntu uses UBUNTU_CODENAME."
        ),
    )
    components: StringOrList = Field(
        default="main",
        description=(
            "DEB822 Components. Defaults to main. When suites is a path ending "
            "in / and components is omitted, the Components field is left empty."
        ),
    )
    pin: list[AptPinSpec] | None = Field(
        default=None,
        description="APT preferences written to /etc/apt/preferences.d before install.",
    )
    debconf: list[NonEmptyStr] | None = Field(
        default=None,
        description="Optional debconf-set-selections preseed lines.",
    )

    @model_validator(mode="after")
    def _ppa_or_explicit_source(self) -> AptRepoSpec:
        if self.ppa is not None:
            if {"uri", "key", "suites", "components"} & self.model_fields_set:
                raise ValueError("a PPA cannot set uri, key, suites, or components")
            return self
        if self.uri is None or self.key is None:
            raise ValueError("uri and key are required when ppa is omitted")
        return self

    def ppa_owner_archive(self) -> tuple[str, str]:
        if self.ppa is None:
            raise EquipError("APT repository is not a PPA.")
        owner, archive = self.ppa.split("/", 1)
        return owner, archive

    def ppa_archive_uri(self) -> str:
        owner, archive = self.ppa_owner_archive()
        return f"https://ppa.launchpadcontent.net/{owner}/{archive}/ubuntu"

    def ppa_launchpad_url(self) -> str:
        owner, archive = self.ppa_owner_archive()
        return f"https://api.launchpad.net/1.0/~{owner}/+archive/ubuntu/{archive}"

    def resolved_name(self, default_name: str) -> str:
        return self.name if self.name is not None else default_name

    def resolved_suites(self) -> tuple[str, ...]:
        if self.suites is None:
            return ()
        return normalize_str_or_list(self.suites)

    def resolved_components(self) -> tuple[str, ...]:
        return normalize_str_or_list(self.components)

    def resolved_debconf(self) -> tuple[str, ...]:
        return tuple(self.debconf) if self.debconf is not None else ()

    def resolved_pins(self) -> tuple[AptPinSpec, ...]:
        return tuple(self.pin) if self.pin is not None else ()


class RpmRepoSpec(_StrictModel):
    """Third-party RPM repository used by dnf."""

    name: RepoName = Field(description="Repository id, also the repo filename stem.")
    baseurl: NonEmptyStr = Field(
        description="RPM repository base URL. dnf expands $releasever and $basearch.",
    )
    gpgkey: NonEmptyStr = Field(
        description="URL of the repository signing key. dnf expands $releasever and $basearch.",
    )
    title: NonEmptyStr | None = Field(
        default=None,
        description="Human-readable repository name. Defaults to the repository id.",
    )
    gpgcheck: StrictBool = Field(
        default=True,
        description="Verify package signatures.",
    )
    repo_gpgcheck: StrictBool = Field(
        default=False,
        description="Verify repository metadata signatures. Mozilla publishes packages over HTTPS with unsigned metadata.",
    )
    priority: StrictInt = Field(
        default=10,
        description="Repository priority. Lower numbers win on dnf.",
    )

    def resolved_title(self) -> str:
        return self.title if self.title is not None else self.name


class RpmManagerSpec(_StrictModel):
    """dnf package, optionally installed from a third-party repository."""

    package: NonEmptyStr
    repo: RpmRepoSpec | None = None


RpmManagerEntry = TypeAliasType("RpmManagerEntry", NonEmptyStr | RpmManagerSpec)


class AptSpec(_StrictModel):
    """APT package entry with optional third-party DEB822 repository."""

    package: NonEmptyStr
    repo: AptRepoSpec | None = None


AptEntry = TypeAliasType("AptEntry", NonEmptyStr | AptSpec)


_SNAP_CHANNEL_RISKS = frozenset({"stable", "candidate", "beta", "edge"})


def _validate_snap_channel(value: str) -> str:
    """Accept the channel grammar used by snap install --channel."""
    parts = value.split("/")
    if len(parts) > 3 or any(not part for part in parts):
        raise ValueError(f"invalid snap channel: {value!r}")
    if len(parts) == 1 or (len(parts) == 2 and parts[0] in _SNAP_CHANNEL_RISKS):
        return value
    if parts[1] not in _SNAP_CHANNEL_RISKS:
        raise ValueError(f"invalid snap channel risk: {value!r}")
    return value


SnapChannel = Annotated[SingleLineStr, AfterValidator(_validate_snap_channel)]


class SnapSpec(_StrictModel):
    """Snap package entry with optional channel and classic confinement."""

    package: NonEmptyStr
    channel: SnapChannel = Field(
        default="stable",
        description="Store channel, such as 'edge' or 'latest/stable'. Snap tracks stable when this is omitted.",
    )
    classic: StrictBool = Field(
        default=False,
        description="Confirm classic confinement. Strict confinement is the default; set true only for snaps published as classic.",
    )


SnapEntry = TypeAliasType("SnapEntry", NonEmptyStr | SnapSpec)


class DebSpec(_StrictModel):
    """Direct .deb download installed through apt."""

    package: NonEmptyStr = Field(description="Installed Debian package name.")
    url: ArchOrString = Field(
        description="Download URL (supports {arch} and {deb_arch}) or arch table."
    )

    def resolve_url(self, arch: ArchName) -> str:
        if isinstance(self.url, str):
            deb_arch = "arm64" if arch == "arm64" else "amd64"
            return self.url.format(arch=arch, deb_arch=deb_arch)
        resolved = self.url.get_for(arch)
        if resolved is None:
            raise EquipError(
                f"Direct .deb package '{self.package}' does not define a URL for {arch}."
            )
        return resolved


class RpmSpec(_StrictModel):
    """Direct .rpm download installed through dnf."""

    package: NonEmptyStr = Field(description="Installed RPM package name.")
    url: ArchOrString = Field(
        description="Download URL (supports {arch} and {rpm_arch}) or arch table."
    )

    def resolve_url(self, arch: ArchName) -> str:
        if isinstance(self.url, str):
            rpm_arch = "aarch64" if arch == "arm64" else "x86_64"
            return self.url.format(arch=arch, rpm_arch=rpm_arch)
        resolved = self.url.get_for(arch)
        if resolved is None:
            raise EquipError(
                f"Direct .rpm package '{self.package}' does not define a URL for {arch}."
            )
        return resolved


class ScriptSpec(_StrictModel):
    """Upstream shell installer script fallback."""

    url: NonEmptyStr = Field(description="Installer script URL.")
    check: NonEmptyStr = Field(
        description=(
            "Binary name checked in PATH or ~/.local/bin. A value containing / "
            "is a path under $XDG_DATA_HOME, or ~/.local/share."
        ),
    )
    args: list[str] = Field(
        default_factory=list,
        json_schema_extra={"default": []},
        description="Arguments passed to the installer after the script path.",
    )
    interpreter: NonEmptyStr = Field(
        default="sh",
        description="Script interpreter.",
    )
    privileged: StrictBool = Field(
        default=False,
        description="Run the installer as root. The default runs it as the current user.",
    )


_LINUX_BACKEND_KEYS = (
    "apt",
    "deb",
    "dnf",
    "rpm",
    "script",
    "snap",
)


class LinuxSpec(_StrictModel):
    """Linux installation backends."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        json_schema_extra={
            "anyOf": [{"required": [key]} for key in _LINUX_BACKEND_KEYS],
        },
    )

    auto_updates: StrictBool | None = Field(
        default=None,
        description="Override top-level auto_updates for Linux.",
    )
    recommended: Literal["apt", "deb", "dnf", "rpm", "script", "snap"] | None = Field(
        default=None,
        description="Declared provider to prefer for a fresh installation.",
    )
    apt: AptEntry | None = Field(
        default=None,
        description="APT package name or table with optional third-party repository.",
    )
    deb: DebSpec | None = Field(
        default=None,
        description="Direct .deb download installed through apt.",
    )
    dnf: RpmManagerEntry | None = Field(
        default=None,
        description="Package name in dnf, or a table with an optional third-party repository.",
    )
    rpm: RpmSpec | None = Field(
        default=None,
        description="Direct .rpm download installed through dnf.",
    )
    script: ScriptSpec | None = Field(
        default=None,
        description="Upstream shell installer script fallback.",
    )
    snap: SnapEntry | None = Field(
        default=None,
        description="Snap package name, or a table with channel and classic confinement.",
    )

    @model_validator(mode="after")
    def _require_backend(self) -> LinuxSpec:
        if not any(getattr(self, key) is not None for key in _LINUX_BACKEND_KEYS):
            raise ValueError("linux section must define at least one backend")
        if self.recommended and getattr(self, self.recommended) is None:
            raise ValueError(
                f"recommended provider '{self.recommended}' is not declared"
            )
        return self
