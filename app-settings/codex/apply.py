# /// script
# requires-python = ">=3.11"
# dependencies = ["tomlkit"]
# ///
"""Apply selected Codex preferences to the live configuration."""

import argparse
import copy
import fcntl
import math
import os
import stat
import tempfile
from collections.abc import Iterator, Mapping, MutableMapping, Sequence
from pathlib import Path
from typing import Protocol, cast, runtime_checkable

import tomlkit
from tomlkit.container import OutOfOrderTableProxy
from tomlkit.exceptions import ParseError
from tomlkit.items import InlineTable, Table
from tomlkit.toml_document import TOMLDocument

Snapshot = tuple[bytes, os.stat_result | None]
Field = tuple[str, ...]


@runtime_checkable
class Unwrappable(Protocol):
    def unwrap(self) -> object: ...


def identity(info: os.stat_result | None):
    if info is None:
        return None
    return (
        info.st_dev,
        info.st_ino,
        info.st_mode,
        info.st_nlink,
        info.st_uid,
        info.st_gid,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    )


def read(path: Path, optional: bool = False) -> Snapshot:
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return b"", None
        raise
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError(f"Expected a regular, unlinked file: {path}")
    data = path.read_bytes()
    if identity(path.lstat()) != identity(info):
        raise ValueError(f"File changed while reading: {path}")
    return data, info


def parse(data: bytes):
    # Without a final line break, tomlkit can join a new key to a dotted value.
    if data and not data.endswith((b"\n", b"\r")):
        data += b"\n"
    return tomlkit.parse(data.decode("utf-8"))


def equivalent(left: object, right: object) -> bool:
    left = left.unwrap() if isinstance(left, Unwrappable) else left
    right = right.unwrap() if isinstance(right, Unwrappable) else right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        left = cast(dict[str, object], left)
        right = cast(dict[str, object], right)
        return left.keys() == right.keys() and all(
            equivalent(left[k], right[k]) for k in left
        )
    if isinstance(left, list):
        left = cast(list[object], left)
        right = cast(list[object], right)
        return len(left) == len(right) and all(
            equivalent(a, b) for a, b in zip(left, right)
        )
    if (
        isinstance(left, float)
        and math.isnan(left)
        and isinstance(right, float)
        and math.isnan(right)
    ):
        return True
    return left == right


def leaves(
    table: Mapping[str, object], prefix: Field = ()
) -> Iterator[tuple[Field, object]]:
    for key, value in table.items():
        path = (*prefix, key)
        if isinstance(value, Mapping):
            yield from leaves(cast(Mapping[str, object], value), path)
        else:
            yield path, value


def paths(value: object) -> set[Field]:
    if not isinstance(value, list):
        raise ValueError("Field paths must be an array of string arrays")  # noqa: TRY004 - Invalid settings values use ValueError.
    result: set[Field] = set()
    for path in cast(list[object], value):
        if (
            not isinstance(path, list)
            or not path
            or not all(isinstance(k, str) and k for k in cast(list[object], path))
        ):
            raise ValueError("Each field path must be a nonempty string array")
        result.add(tuple(cast(list[str], path)))
    return result


def plan(
    live: TOMLDocument,
    sources: Sequence[Mapping[str, object]],
    local: Mapping[str, object],
):
    updates: dict[Field, object] = {}
    for source in sources:
        if {"settings", "remove", "preserve"} & source.keys():
            raise ValueError("Managed settings cannot include control fields")
        for path, value in leaves(source):
            if path in updates:
                raise ValueError(f"Duplicate managed field: {path}")
            updates[path] = value
    for path in updates:
        if any(path[:i] in updates for i in range(1, len(path))):
            raise ValueError(f"Field paths cannot overlap: {path}")

    if set(local) - {"preserve"}:
        raise ValueError("Unknown local settings field")
    preserved = paths(local.get("preserve", []))
    result = copy.deepcopy(live)
    changed: list[Field] = []
    for path in sorted(set(updates) - preserved):
        table: MutableMapping[str, object] = result
        for key in path[:-1]:
            if key not in table:
                # A section header inside a dotted assignment can capture later keys.
                inline = isinstance(table, (InlineTable, OutOfOrderTableProxy)) or (
                    isinstance(table, Table) and table.is_super_table()
                )
                table[key] = tomlkit.inline_table() if inline else tomlkit.table()
            if not isinstance(table[key], Mapping):
                raise ValueError(f"Expected a table at {path}")  # noqa: TRY004 - Invalid settings values use ValueError.
            table = cast(MutableMapping[str, object], table[key])
        key = path[-1]
        if key not in table or not equivalent(table[key], updates[path]):
            if key in table and isinstance(table[key], Mapping):
                raise ValueError(f"Cannot replace a table: {path}")
            table[key] = copy.deepcopy(updates[path])
            changed.append(path)
    candidate = tomlkit.dumps(result).encode("utf-8")
    if not equivalent(parse(candidate), result):
        raise ValueError("Candidate TOML did not round-trip")
    return candidate, changed


def unchanged(path: Path, snapshot: Snapshot):
    data, info = read(path, optional=True)
    if data != snapshot[0] or identity(info) != identity(snapshot[1]):
        raise ValueError(f"File changed; run apply again: {path}")


def publish(
    path: Path,
    snapshot: Snapshot,
    candidate: bytes,
    inputs: Sequence[tuple[Path, Snapshot]],
):
    """Back up and atomically replace a configuration after snapshot checks."""
    data, info = snapshot
    mode = stat.S_IMODE(info.st_mode) if info else 0o600
    fd, name = tempfile.mkstemp(prefix=".codex-settings-", dir=path.parent)
    staged = Path(name)
    backup = None
    try:
        with os.fdopen(fd, "wb") as stream:
            _ = stream.write(candidate)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        for source, original in inputs:
            unchanged(source, original)
        unchanged(path, snapshot)
        if info:
            backup_dir = path.parent / "settings-sync-backups"
            backup_dir.mkdir(mode=0o700, exist_ok=True)
            if (
                backup_dir.is_symlink()
                or stat.S_IMODE(backup_dir.stat().st_mode) != 0o700
            ):
                raise ValueError("Backup directory must be private and not a symlink")
            backup_fd, backup_name = tempfile.mkstemp(
                prefix="config-", suffix=".toml", dir=backup_dir
            )
            backup = Path(backup_name)
            with os.fdopen(backup_fd, "wb") as stream:
                _ = stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        for source, original in inputs:
            unchanged(source, original)
        unchanged(path, snapshot)
        os.replace(staged, path)
        return backup
    finally:
        staged.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and list changes without writing",
    )
    _ = parser.add_argument(
        "--environment",
        required=True,
        choices=("external", "internal"),
        help="Machine environment from chezmoi data",
    )
    args = parser.parse_args()
    directory = Path(__file__).resolve().parent
    sources = [directory / "settings.shared.toml"]
    if args.environment == "internal":
        sources.append(directory / "settings.internal.toml")
    local_path = Path.home() / ".config/codex-settings/settings.local.toml"
    codex_home = Path(
        os.environ.get("CODEX_HOME", str(Path.home() / ".codex"))
    ).expanduser()
    live_path = codex_home / "config.toml"
    inputs = [(path, read(path)) for path in sources]
    managed: list[Mapping[str, object]] = [parse(data) for _, (data, _) in inputs]
    instructions_path = directory / "developer-instructions.txt"
    instructions = read(instructions_path)
    inputs.append((instructions_path, instructions))
    managed.append({"developer_instructions": instructions[0].decode("utf-8")})
    local = read(local_path, optional=True)
    snapshot = read(live_path, optional=True)
    candidate, changed = plan(parse(snapshot[0]), managed, parse(local[0]))
    for field in changed:
        print("Change: " + repr(list(field)))
    if cast(bool, args.dry_run) or not changed:
        print("Candidate valid; " + ("no changes." if not changed else "dry run only."))
        return
    codex_home.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = codex_home / ".settings-sync.lock"
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        backup = publish(live_path, snapshot, candidate, [*inputs, (local_path, local)])
    print(f"Applied {len(changed)} field changes. Backup: {backup or 'new file'}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ParseError) as error:
        raise SystemExit(f"Error: {error}") from error
