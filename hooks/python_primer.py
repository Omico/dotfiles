#!/usr/bin/env python3
"""Remind agents to run the Python primer checks after editing Python files."""

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import TypeAlias, TypedDict, cast

Json: TypeAlias = str | int | float | bool | None | list["Json"] | dict[str, "Json"]
Payload: TypeAlias = dict[str, Json]

ROOT = Path(__file__).resolve().parents[1]
CHECKS = (
    "uv run --locked ruff format --check .",
    "uv run --locked ruff check .",
    "uv run --locked basedpyright",
    "uv run --locked pytest",
)
EDIT_EVENTS = {"afterfileedit", "aftertabfileedit"}
EDIT_TOOLS = {
    "apply_patch",
    "applypatch",
    "edit",
    "editnotebook",
    "strreplace",
    "tabwrite",
    "write",
}
SHELL_EVENTS = {"aftershellexecution"}
SHELL_TOOLS = {"bash", "exec", "local_shell", "shell", "shell_command"}
SKIP_PARTS = {".venv", "__pycache__", "node_modules"}


class PrimerState(TypedDict):
    pending: list[str]
    verified: list[str]
    reminders: int


def main() -> None:
    try:
        mode = sys.argv[1] if len(sys.argv) > 1 else ""
        payload = read_payload()
        if mode == "record":
            record(payload)
            emit({})
        elif mode == "finish":
            emit(finish(payload))
        else:
            emit({})
    except (OSError, TypeError, ValueError):
        emit({})


def read_payload() -> Payload:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    payload = cast(Json, json.loads(raw))
    if not isinstance(payload, dict):
        return {}
    return payload


def record(payload: Payload) -> None:
    path = state_path(payload)
    if edit_event(payload) or (
        not tool_name(payload)
        and not event_name(payload)
        and exit_code(payload) is None
    ):
        paths = python_paths(payload)
        if not paths:
            return
        state = load_state(path)
        state["pending"] = sorted(set(state["pending"]) | set(paths))
        state["verified"] = []
        state["reminders"] = 0
        save_state(path, state)
        return
    if tool_name(payload) and not shell_event(payload):
        return
    if exit_code(payload) != 0:
        return
    matched = completed_checks(payload)
    if not matched:
        return
    state = load_state(path)
    if not state["pending"]:
        return
    verified = set(state["verified"])
    if matched <= verified:
        return
    state["verified"] = sorted(verified | matched)
    save_state(path, state)


def finish(payload: Payload) -> dict[str, str]:
    status = payload.get("status")
    if status in {"aborted", "error"}:
        return {}
    loop_count = payload.get("loop_count")
    if isinstance(loop_count, int) and loop_count >= 2:
        return {}
    path = state_path(payload)
    state = load_state(path)
    if not state["pending"]:
        return {}
    if set(CHECKS) <= set(state["verified"]):
        path.unlink(missing_ok=True)
        return {}
    if state["reminders"] >= 2:
        return {}
    state["reminders"] += 1
    save_state(path, state)
    message = (
        "Python files changed in this session and the Python primer checks "
        "have not all succeeded since then. Read "
        "docs/src/project-primer/python.md and run its verification commands "
        "from the repository root. Fix every reported issue before stopping."
    )
    if codex_event(payload):
        return {"decision": "block", "reason": message}
    return {"followup_message": message}


def edit_event(payload: Payload) -> bool:
    return event_name(payload) in EDIT_EVENTS or tool_name(payload) in EDIT_TOOLS


def shell_event(payload: Payload) -> bool:
    return event_name(payload) in SHELL_EVENTS or tool_name(payload) in SHELL_TOOLS


def codex_event(payload: Payload) -> bool:
    event = str(payload.get("hook_event_name") or payload.get("event") or "")
    return bool(event) and event[0].isupper()


def event_name(payload: Payload) -> str:
    event = payload.get("hook_event_name") or payload.get("event") or ""
    return str(event).lower()


def tool_name(payload: Payload) -> str:
    for key in ("tool_name", "toolName"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            return value.rsplit(".", 1)[-1].lower()
    tool = payload.get("tool")
    if isinstance(tool, dict):
        value = tool.get("name") or tool.get("tool_name")
        if isinstance(value, str) and value:
            return value.rsplit(".", 1)[-1].lower()
    return ""


def completed_checks(payload: Payload) -> set[str]:
    inputs = payload.get("tool_input", payload)
    if not isinstance(inputs, dict):
        return set()
    cwd = payload.get("cwd")
    base = ROOT / cwd if isinstance(cwd, str) else ROOT
    workdir = inputs.get("workdir")
    if not workdir and inputs is not payload:
        workdir = inputs.get("cwd")
    if isinstance(workdir, str):
        base = base / workdir
    if base.resolve() != ROOT:
        return set()
    command = inputs.get("command") or inputs.get("cmd")
    if isinstance(command, list):
        if (
            len(command) == 3
            and isinstance(command[0], str)
            and Path(command[0]).name in {"bash", "sh", "zsh", "fish"}
            and command[1] in ("-c", "-lc")
        ):
            command = command[2]
        else:
            return {check for check in CHECKS if check.split() == command}
    if not isinstance(command, str):
        return set()
    # A successful && chain confirms every step. Other shell constructs may mask failures.
    checks = {step.strip() for step in command.split("&&")}
    return checks if checks.issubset(CHECKS) else set()


def exit_code(payload: Payload) -> int | None:
    found: list[int] = []
    walk_exit_codes(payload, None, found)
    if not found:
        return None
    return found[0]


def walk_exit_codes(value: Json, key: str | None, found: list[int]) -> None:
    if key in {"exit_code", "exitCode", "exit_status"} and isinstance(value, int):
        found.append(value)
        return
    if isinstance(value, dict):
        for child_key, item in value.items():
            walk_exit_codes(item, child_key, found)
        return
    if isinstance(value, list):
        for item in value:
            walk_exit_codes(item, key, found)


def python_paths(payload: Payload) -> list[str]:
    inputs = payload.get("tool_input")
    fields = inputs if isinstance(inputs, dict) else payload
    paths: set[str] = set()
    for key in ("file_path", "path", "filePath", "notebook_path"):
        value = fields.get(key)
        if isinstance(value, str) and (path := python_path(value)):
            paths.add(path)
    if tool_name(payload) in {"apply_patch", "applypatch"}:
        patch = fields.get("command") or fields.get("input")
        if isinstance(patch, str):
            for line in patch.splitlines():
                header, _, name = line.partition(": ")
                if header in {
                    "*** Add File",
                    "*** Update File",
                    "*** Delete File",
                    "*** Move to",
                } and (path := python_path(name)):
                    paths.add(path)
    return sorted(paths)


def python_path(value: str) -> str | None:
    raw = value.strip().strip("\"'").removeprefix("file://")
    if not raw.endswith(".py"):
        return None
    path = Path(raw)
    if path.is_absolute():
        try:
            relative = path.resolve().relative_to(ROOT)
        except ValueError:
            return None
    else:
        relative = Path(raw)
    if ".." in relative.parts or any(part in SKIP_PARTS for part in relative.parts):
        return None
    return relative.as_posix()


def load_state(path: Path) -> PrimerState:
    try:
        loaded = cast(Json, json.loads(path.read_text()))
    except (FileNotFoundError, json.JSONDecodeError):
        return {"pending": [], "verified": [], "reminders": 0}
    if not isinstance(loaded, dict):
        return {"pending": [], "verified": [], "reminders": 0}
    pending = loaded.get("pending")
    verified = loaded.get("verified")
    reminders = loaded.get("reminders")
    return {
        "pending": [v for v in pending if isinstance(v, str)]
        if isinstance(pending, list)
        else [],
        "verified": [v for v in verified if isinstance(v, str)]
        if isinstance(verified, list)
        else [],
        "reminders": reminders if isinstance(reminders, int) else 0,
    }


def save_state(path: Path, state: PrimerState) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(state, stream, indent=2)
            _ = stream.write("\n")
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def state_path(payload: Payload) -> Path:
    override = os.environ.get("PYTHON_PRIMER_STATE")
    base = (
        Path(override) if override else ROOT / ".cache" / "python-primer" / "state.json"
    )
    for key in ("session_id", "conversation_id"):
        value = payload.get(key)
        if isinstance(value, str) and value:
            digest = hashlib.sha256(value.encode()).hexdigest()
            return base.with_stem(f"{base.stem}-{key}-{digest}")
    return base


def emit(payload: dict[str, str]) -> None:
    _ = sys.stdout.write(json.dumps(payload) + "\n")


if __name__ == "__main__":
    main()
