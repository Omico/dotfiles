#!/usr/bin/env python3
"""Remind agents to run the Python primer checks after editing Python files."""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS = (
    "uv run --locked ruff format --check",
    "uv run --locked ruff check",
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


def read_payload() -> dict[str, object]:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        return {}
    return payload


def record(payload: dict[str, object]) -> None:
    if edit_event(payload) or (
        not shell_event(payload)
        and exit_code(payload) is None
        and python_paths(payload)
    ):
        paths = python_paths(payload)
        if not paths:
            return
        state = load_state()
        pending = state["pending"]
        if not isinstance(pending, list):
            pending = []
        state["pending"] = sorted(set(pending) | set(paths))
        state["verified"] = []
        state["reminders"] = 0
        save_state(state)
        return
    if (shell_event(payload) or exit_code(payload) is not None) and exit_code(
        payload
    ) == 0:
        matched = [check for check in CHECKS if check in command_text(payload)]
        if not matched:
            return
        state = load_state()
        verified = set(state["verified"])
        if set(matched) <= verified:
            return
        state["verified"] = sorted(verified | set(matched))
        save_state(state)


def finish(payload: dict[str, object]) -> dict[str, str]:
    status = payload.get("status")
    if status in {"aborted", "error"}:
        return {}
    loop_count = payload.get("loop_count")
    if isinstance(loop_count, int) and loop_count >= 2:
        return {}
    state = load_state()
    if not state["pending"]:
        return {}
    if set(CHECKS) <= set(state["verified"]):
        save_state({"pending": [], "verified": [], "reminders": 0})
        return {}
    if state["reminders"] >= 2:
        return {}
    state["reminders"] += 1
    save_state(state)
    message = (
        "Python files changed in this session and the Python primer checks "
        "have not all succeeded since then. Read "
        "docs/src/project-primer/python.md and run its verification commands "
        "from the repository root. Fix every reported issue before stopping."
    )
    if codex_event(payload):
        return {"decision": "block", "reason": message}
    return {"followup_message": message}


def edit_event(payload: dict[str, object]) -> bool:
    return event_name(payload) in EDIT_EVENTS or tool_name(payload) in EDIT_TOOLS


def shell_event(payload: dict[str, object]) -> bool:
    return event_name(payload) in SHELL_EVENTS or tool_name(payload) in SHELL_TOOLS


def codex_event(payload: dict[str, object]) -> bool:
    event = str(payload.get("hook_event_name") or payload.get("event") or "")
    return bool(event) and event[0].isupper()


def event_name(payload: dict[str, object]) -> str:
    event = payload.get("hook_event_name") or payload.get("event") or ""
    return str(event).lower()


def tool_name(payload: dict[str, object]) -> str:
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


def command_text(payload: dict[str, object]) -> str:
    chunks: list[str] = []
    walk_commands(payload, chunks)
    return "\n".join(chunks)


def walk_commands(value: object, chunks: list[str]) -> None:
    if isinstance(value, str):
        if "uv run --locked" in value:
            chunks.append(value)
        return
    if isinstance(value, dict):
        for item in value.values():
            walk_commands(item, chunks)
        return
    if isinstance(value, list):
        for item in value:
            walk_commands(item, chunks)


def exit_code(payload: dict[str, object]) -> int | None:
    found: list[int] = []
    walk_exit_codes(payload, None, found)
    if not found:
        return None
    return found[0]


def walk_exit_codes(value: object, key: str | None, found: list[int]) -> None:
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


def python_paths(payload: dict[str, object]) -> list[str]:
    found: list[str] = []
    walk_paths(payload, found)
    return sorted(set(found))


def walk_paths(value: object, found: list[str]) -> None:
    if isinstance(value, str):
        relative = python_path(value)
        if relative is not None:
            found.append(relative)
        return
    if isinstance(value, dict):
        for item in value.values():
            walk_paths(item, found)
        return
    if isinstance(value, list):
        for item in value:
            walk_paths(item, found)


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


def load_state() -> dict[str, list[str] | int]:
    path = state_path()
    if not path.is_file():
        return {"pending": [], "verified": [], "reminders": 0}
    loaded = json.loads(path.read_text())
    if not isinstance(loaded, dict):
        return {"pending": [], "verified": [], "reminders": 0}
    pending = loaded.get("pending")
    verified = loaded.get("verified")
    reminders = loaded.get("reminders")
    return {
        "pending": pending if isinstance(pending, list) else [],
        "verified": verified if isinstance(verified, list) else [],
        "reminders": reminders if isinstance(reminders, int) else 0,
    }


def save_state(state: dict[str, list[str] | int]) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2) + "\n")


def state_path() -> Path:
    override = os.environ.get("PYTHON_PRIMER_STATE")
    if override:
        return Path(override)
    return ROOT / ".cache" / "python-primer" / "state.json"


def emit(payload: dict[str, str]) -> None:
    sys.stdout.write(json.dumps(payload) + "\n")


if __name__ == "__main__":
    main()
