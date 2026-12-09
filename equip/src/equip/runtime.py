"""Host platform detection, architecture, user directories, privilege elevation, and side-effect environment."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import httpx
from platformdirs import PlatformDirs

from equip.errors import EquipError
from equip.platform import ArchName, OsName

PRIVILEGE_ESCALATORS: tuple[str, ...] = ("sudo", "doas")

CommandRunner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]
InteractiveRunner = Callable[[Sequence[str]], int]
WhichFn = Callable[[str], str | None]
TextFetcher = Callable[[str, Mapping[str, str]], str]
BinaryDownloader = Callable[[str, Path], None]
UrlProber = Callable[[str], int]


def detect_os(override: str | None = None) -> OsName:
    """Return the normalized OS name for the active host or an explicit override."""
    raw = (override or sys.platform).lower()
    if raw in ("darwin", "macos"):
        return "darwin"
    if raw.startswith("linux"):
        return "linux"
    if raw in ("windows", "win32", "cygwin", "msys"):
        return "windows"
    raise EquipError(f"Unsupported platform: {raw}")


def detect_arch(override: str | None = None) -> ArchName:
    """Return the normalized CPU architecture for the active host or an explicit override."""
    raw = (override or platform.machine()).lower()
    if raw in ("arm64", "aarch64"):
        return "arm64"
    if raw in ("x86_64", "amd64", "x64"):
        return "x86_64"
    raise EquipError(f"Unsupported architecture: {raw}")


def _detect_is_root() -> bool:
    geteuid = getattr(os, "geteuid", None)
    if callable(geteuid):
        return bool(geteuid() == 0)
    return False


def _detect_is_interactive() -> bool:
    try:
        return bool(sys.stdin.isatty())
    except (AttributeError, OSError):
        return False


def _resolve_env_dir(env: Mapping[str, str], key: str) -> Path | None:
    value = env.get(key, "").strip()
    if value:
        candidate = Path(value)
        if candidate.is_absolute():
            return candidate
    return None


@dataclass(frozen=True, slots=True)
class UserPaths:
    """Resolved user-scoped runtime directories."""

    home: Path
    bin_dir: Path
    cache_dir: Path
    data_dir: Path
    config_dir: Path
    applications_dir: Path

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> UserPaths:
        environ = os.environ if env is None else env
        home_override = environ.get("HOME", "").strip()
        home = Path(home_override) if home_override else Path.home()
        dirs = PlatformDirs(appname="equip", appauthor=False)

        xdg_cache = _resolve_env_dir(environ, "XDG_CACHE_HOME")
        xdg_config = _resolve_env_dir(environ, "XDG_CONFIG_HOME")
        xdg_data = _resolve_env_dir(environ, "XDG_DATA_HOME")

        cache_dir = (
            xdg_cache / "equip" if xdg_cache is not None else dirs.user_cache_path
        )
        config_dir = (
            xdg_config / "equip" if xdg_config is not None else dirs.user_config_path
        )
        # Keep Unix-style shared user data root (completions/manpages) consistent.
        data_dir = xdg_data if xdg_data is not None else home / ".local" / "share"

        apps_override = environ.get("EQUIP_APPLICATIONS_DIR", "").strip()
        applications_dir = (
            Path(apps_override) if apps_override else Path("/Applications")
        )
        return cls(
            home=home,
            bin_dir=home / ".local" / "bin",
            cache_dir=cache_dir,
            data_dir=data_dir,
            config_dir=config_dir,
            applications_dir=applications_dir,
        )


_HTTP_CLIENT: httpx.Client | None = None


def _http_client() -> httpx.Client:
    global _HTTP_CLIENT
    if _HTTP_CLIENT is None:
        _HTTP_CLIENT = httpx.Client(
            follow_redirects=True,
            headers={"User-Agent": "equip/0.1.0"},
        )
    return _HTTP_CLIENT


def default_command_runner(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            list(argv),
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        cmd = argv[0] if argv else "<empty>"
        raise EquipError(f"Required executable not found: {cmd}") from exc


def default_interactive_runner(argv: Sequence[str]) -> int:
    """Execute a mutating command with inherited terminal stdio."""
    try:
        result = subprocess.run(list(argv), check=False)
    except FileNotFoundError as exc:
        cmd = argv[0] if argv else "<empty>"
        raise EquipError(f"Required executable not found: {cmd}") from exc
    return result.returncode


def default_fetch_text(url: str, headers: Mapping[str, str]) -> str:
    """Fetch a UTF-8 text response over HTTP(S)."""
    try:
        response = _http_client().get(url, headers=dict(headers), timeout=30.0)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        raise EquipError(
            f"Failed to fetch '{url}': HTTP {exc.response.status_code}"
        ) from exc
    except httpx.HTTPError as exc:
        raise EquipError(f"Failed to fetch '{url}': {exc}") from exc
    return response.text


def default_download_file(url: str, destination: Path) -> None:
    """Atomically stream-download url into destination."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        dir=destination.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        with (
            os.fdopen(fd, "wb") as handle,
            _http_client().stream("GET", url, timeout=120.0) as response,
        ):
            response.raise_for_status()
            for chunk in response.iter_bytes():
                handle.write(chunk)
        os.replace(tmp_path, destination)
    except (OSError, httpx.HTTPError) as exc:
        tmp_path.unlink(missing_ok=True)
        raise EquipError(f"Failed to download '{url}': {exc}") from exc


def default_probe_url(url: str) -> int:
    """Verify URL reachability without downloading full payloads (HEAD with Range-GET fallback)."""
    client = _http_client()
    try:
        response = client.head(url, timeout=15.0)
        if response.is_success:
            return response.status_code
        if response.status_code not in (400, 403, 405, 501):
            raise EquipError(
                f"URL '{url}' returned HTTP {response.status_code} ({response.reason_phrase})."
            )
    except httpx.HTTPError as exc:
        raise EquipError(f"Failed to reach '{url}': {exc}") from exc

    try:
        with client.stream(
            "GET",
            url,
            headers={"Range": "bytes=0-0"},
            timeout=15.0,
        ) as response:
            if response.is_success:
                next(response.iter_bytes(chunk_size=1), b"")
                return response.status_code
            raise EquipError(
                f"URL '{url}' returned HTTP {response.status_code} ({response.reason_phrase})."
            )
    except httpx.HTTPError as exc:
        raise EquipError(f"Failed to reach '{url}': {exc}") from exc


@dataclass(frozen=True, slots=True)
class Environment:
    """Injectable host capabilities and paths for a single equip run."""

    os_name: OsName
    paths: UserPaths
    arch: ArchName = field(default_factory=detect_arch)
    env: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    is_root: bool = field(default_factory=_detect_is_root)
    is_interactive: bool = True
    runner: CommandRunner = default_command_runner
    interactive_runner: InteractiveRunner | None = None
    which: WhichFn = shutil.which
    fetch_text: TextFetcher = default_fetch_text
    download_file: BinaryDownloader = default_download_file
    probe_url: UrlProber = default_probe_url

    @classmethod
    def host(
        cls,
        *,
        os_override: str | None = None,
        arch_override: str | None = None,
        non_interactive: bool = False,
        env: Mapping[str, str] | None = None,
    ) -> Environment:
        environ = dict(os.environ) if env is None else dict(env)
        interactive = False if non_interactive else _detect_is_interactive()
        return cls(
            os_name=detect_os(os_override),
            arch=detect_arch(arch_override),
            paths=UserPaths.from_env(environ),
            env=environ,
            is_interactive=interactive,
            interactive_runner=default_interactive_runner,
        )

    def _find_escalator(self) -> str:
        for escalator in PRIVILEGE_ESCALATORS:
            if self.which(escalator) is not None:
                return escalator
        tools = " or ".join(PRIVILEGE_ESCALATORS)
        raise EquipError(f"Root privileges required, but neither {tools} is available.")

    def elevate(self, argv: Sequence[str]) -> list[str]:
        """Prefix argv with an available privilege escalator unless already root."""
        cmd = list(argv)
        if self.is_root or self.os_name == "windows":
            return cmd
        escalator = self._find_escalator()
        if not self.is_interactive:
            return [escalator, "-n", *cmd]
        return [escalator, *cmd]

    def preflight_privilege(self) -> None:
        """Verify privilege elevation is available before mutating host state."""
        if self.is_root or self.os_name == "windows":
            return
        escalator = self._find_escalator()
        if not self.is_interactive:
            result = self.run_capture([escalator, "-n", "true"])
            if result.returncode != 0:
                raise EquipError(
                    f"Non-interactive mode cannot prompt for {escalator} password; "
                    f"configure passwordless {escalator} or run interactively."
                )

    def run_capture(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        """Run a read-only probe command and capture its stdout/stderr."""
        try:
            return self.runner(argv)
        except FileNotFoundError as exc:
            cmd = argv[0] if argv else "<empty>"
            raise EquipError(f"Required executable not found: {cmd}") from exc

    def run_checked(
        self, argv: Sequence[str], action: str, *, accepted: tuple[int, ...] = (0,)
    ) -> str:
        """Return captured output unless the command reports an unexpected exit."""
        result = self.run_capture(argv)
        if result.returncode not in accepted:
            detail = (result.stderr or result.stdout or "").strip()
            raise EquipError(
                f"{action} failed (exit {result.returncode})"
                + (f": {detail}" if detail else ".")
            )
        return result.stdout

    def run_action(
        self,
        argv: Sequence[str],
        action: str,
        *,
        privileged: bool = False,
    ) -> None:
        """Run a mutating command with optional privilege elevation and stdio passthrough."""
        final_argv = self.elevate(argv) if privileged else list(argv)
        if self.interactive_runner is not None:
            code = self.interactive_runner(final_argv)
            if code != 0:
                raise EquipError(f"{action} failed (exit {code}).")
            return
        self.run_checked(final_argv, action)
