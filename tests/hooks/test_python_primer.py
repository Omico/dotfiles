"""The Python primer hook records edits and reminds each client once."""

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "hooks" / "python_primer.py"


def run_hook(tmp_path: Path, mode: str, payload: dict[str, object]) -> dict[str, str]:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), mode],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=False,
        env={**os.environ, "PYTHON_PRIMER_STATE": str(tmp_path / "state.json")},
    )
    assert result.returncode == 0, result.stderr
    return cast(dict[str, str], json.loads(result.stdout))


def test_cursor_stop_reminds_until_the_primer_checks_succeed(tmp_path: Path) -> None:
    edited = run_hook(
        tmp_path,
        "record",
        {
            "hook_event_name": "afterFileEdit",
            "file_path": str(ROOT / "tests" / "hooks" / "test_python_primer.py"),
        },
    )
    assert edited == {}
    reminder = run_hook(tmp_path, "finish", {"hook_event_name": "stop"})
    assert "docs/src/project-primer/python.md" in reminder["followup_message"]
    verified = run_hook(
        tmp_path,
        "record",
        {
            "hook_event_name": "afterShellExecution",
            "command": (
                "uv run --locked ruff check . && "
                "uv run --locked ruff format --check . && "
                "uv run --locked basedpyright && "
                "uv run --locked pytest"
            ),
            "exit_code": 0,
        },
    )
    assert verified == {}
    assert run_hook(tmp_path, "finish", {"hook_event_name": "stop"}) == {}


@pytest.mark.parametrize(
    ("full", "partial"),
    [
        ("ruff check .", "ruff check hooks"),
        ("ruff format --check .", "ruff format --check hooks"),
        ("basedpyright", "basedpyright scripts"),
        ("pytest", "pytest tests/hooks"),
        ("pytest", "pytest -k primer"),
    ],
)
def test_partial_check_cannot_complete_verification(
    tmp_path: Path, full: str, partial: str
) -> None:
    _ = run_hook(tmp_path, "record", {"file_path": "hooks/python_primer.py"})
    for check in ("ruff check .", "ruff format --check .", "basedpyright", "pytest"):
        command = partial if check == full else check
        _ = run_hook(
            tmp_path,
            "record",
            {"command": f"uv run --locked {command}", "exit_code": 0},
        )
    assert "followup_message" in run_hook(tmp_path, "finish", {})
    _ = run_hook(
        tmp_path, "record", {"command": f"uv run --locked {full}", "exit_code": 0}
    )
    assert run_hook(tmp_path, "finish", {}) == {}


def test_codex_counts_only_executed_checks_in_the_project_root(tmp_path: Path) -> None:
    _ = run_hook(tmp_path, "record", {"file_path": "hooks/python_primer.py"})
    checks = (
        "uv run --locked ruff check . && uv run --locked ruff format --check . && "
        "uv run --locked basedpyright && uv run --locked pytest"
    )

    def record(cmd: str | list[str], workdir: Path, cwd: Path = ROOT) -> None:
        _ = run_hook(
            tmp_path,
            "record",
            {
                "hook_event_name": "PostToolUse",
                "cwd": str(cwd),
                "tool_input": {"cmd": cmd, "workdir": str(workdir)},
                "tool_response": {"exit_code": 0, "output": checks},
            },
        )

    record("cat commands.txt", ROOT)
    record(checks, ROOT / "tests")
    record(checks, Path("."), ROOT / "tests")
    record(["echo", "-c", checks], ROOT)
    record(f"{checks} || true", ROOT)
    assert (
        run_hook(tmp_path, "finish", {"hook_event_name": "Stop"})["decision"] == "block"
    )
    record(["/bin/bash", "-lc", checks], ROOT)
    assert run_hook(tmp_path, "finish", {"hook_event_name": "Stop"}) == {}
    _ = run_hook(tmp_path, "record", {"file_path": "hooks/python_primer.py"})
    assert (
        run_hook(tmp_path, "finish", {"hook_event_name": "Stop"})["decision"] == "block"
    )


def test_format_check_does_not_count_as_ruff_check(tmp_path: Path) -> None:
    _ = run_hook(
        tmp_path,
        "record",
        {"hook_event_name": "afterFileEdit", "file_path": "tests/hooks/a.py"},
    )
    _ = run_hook(
        tmp_path,
        "record",
        {
            "hook_event_name": "afterShellExecution",
            "command": "uv run --locked ruff format --check .",
            "exit_code": 0,
        },
    )
    reminder = run_hook(tmp_path, "finish", {"hook_event_name": "stop"})
    assert "followup_message" in reminder


def test_failed_check_does_not_clear_the_reminder(tmp_path: Path) -> None:
    _ = run_hook(
        tmp_path,
        "record",
        {"hook_event_name": "afterFileEdit", "file_path": "hooks/python_primer.py"},
    )
    _ = run_hook(
        tmp_path,
        "record",
        {
            "command": (
                "uv run --locked ruff check . && uv run --locked ruff format --check . && "
                "uv run --locked basedpyright"
            ),
            "exit_code": 0,
        },
    )
    _ = run_hook(
        tmp_path,
        "record",
        {
            "hook_event_name": "afterShellExecution",
            "command": "uv run --locked pytest",
            "exit_code": 1,
        },
    )
    assert "followup_message" in run_hook(
        tmp_path, "finish", {"hook_event_name": "stop"}
    )
    _ = run_hook(
        tmp_path, "record", {"command": "uv run --locked pytest", "exit_code": 0}
    )
    assert run_hook(tmp_path, "finish", {}) == {}


def test_codex_stop_blocks_with_the_same_instruction(tmp_path: Path) -> None:
    _ = run_hook(
        tmp_path,
        "record",
        {"hook_event_name": "PostToolUse", "tool_name": "apply_patch", "path": "a.py"},
    )
    blocked = run_hook(tmp_path, "finish", {"hook_event_name": "Stop"})
    assert blocked["decision"] == "block"
    assert "docs/src/project-primer/python.md" in blocked["reason"]


def test_aborted_stop_and_non_python_edits_stay_quiet(tmp_path: Path) -> None:
    assert (
        run_hook(tmp_path, "finish", {"hook_event_name": "stop", "status": "aborted"})
        == {}
    )
    _ = run_hook(
        tmp_path,
        "record",
        {"hook_event_name": "afterFileEdit", "file_path": "docs/src/index.md"},
    )
    assert run_hook(tmp_path, "finish", {"hook_event_name": "stop"}) == {}


def test_reminder_stops_after_two_followups(tmp_path: Path) -> None:
    _ = run_hook(
        tmp_path,
        "record",
        {"hook_event_name": "afterFileEdit", "file_path": "tests/hooks/a.py"},
    )
    assert "followup_message" in run_hook(
        tmp_path, "finish", {"hook_event_name": "stop"}
    )
    assert "followup_message" in run_hook(
        tmp_path, "finish", {"hook_event_name": "stop"}
    )
    assert run_hook(tmp_path, "finish", {"hook_event_name": "stop"}) == {}


def test_records_edits_and_checks_without_an_event_name(tmp_path: Path) -> None:
    _ = run_hook(tmp_path, "record", {"file_path": "tests/hooks/a.py"})
    assert "followup_message" in run_hook(
        tmp_path, "finish", {"hook_event_name": "stop"}
    )
    _ = run_hook(
        tmp_path,
        "record",
        {
            "command": (
                "uv run --locked ruff check . && "
                "uv run --locked ruff format --check . && "
                "uv run --locked basedpyright && "
                "uv run --locked pytest"
            ),
            "exit_code": 0,
        },
    )
    assert run_hook(tmp_path, "finish", {"hook_event_name": "stop"}) == {}


def test_edit_restores_reminders_after_invalid_state(tmp_path: Path) -> None:
    _ = (tmp_path / "state.json").write_text("{}}")
    _ = run_hook(tmp_path, "record", {"file_path": "hooks/python_primer.py"})
    assert "followup_message" in run_hook(tmp_path, "finish", {})


def test_invalid_input_does_not_fail_the_hook(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "finish"],
        input="not-json",
        text=True,
        capture_output=True,
        check=False,
        env={**os.environ, "PYTHON_PRIMER_STATE": str(tmp_path / "state.json")},
    )
    assert result.returncode == 0
    assert json.loads(result.stdout) == {}


@pytest.mark.parametrize("key", ["session_id", "conversation_id"])
def test_sessions_do_not_share_checks_or_reminders(tmp_path: Path, key: str) -> None:
    a: dict[str, object] = {key: "a"}
    b: dict[str, object] = {key: "b"}
    _ = run_hook(tmp_path, "record", {**a, "file_path": "a.py"})
    assert run_hook(tmp_path, "finish", b) == {}
    _ = run_hook(tmp_path, "record", {**b, "file_path": "b.py"})
    _ = run_hook(
        tmp_path,
        "record",
        {
            **b,
            "command": "uv run --locked ruff check . && uv run --locked ruff format --check . && uv run --locked basedpyright && uv run --locked pytest",
            "exit_code": 0,
        },
    )
    assert run_hook(tmp_path, "finish", b) == {}
    for _attempt in range(2):
        assert "followup_message" in run_hook(tmp_path, "finish", a)
    assert run_hook(tmp_path, "finish", a) == {}


@pytest.mark.parametrize(
    "header", ["Add File", "Update File", "Delete File", "Move to"]
)
def test_patch_headers_record_python_changes(tmp_path: Path, header: str) -> None:
    patch = f"*** Begin Patch\n*** {header}: hooks/example.py\n*** End Patch"
    _ = run_hook(
        tmp_path,
        "record",
        {
            "hook_event_name": "PostToolUse",
            "tool_name": "apply_patch",
            "tool_input": {"command": patch},
        },
    )
    assert (
        run_hook(tmp_path, "finish", {"hook_event_name": "Stop"})["decision"] == "block"
    )


def test_reading_or_mentioning_python_paths_does_not_record_edits(
    tmp_path: Path,
) -> None:
    for tool, fields in (
        ("Read", {"file_path": "hooks/example.py"}),
        ("Write", {"path": "docs.md", "content": "hooks/example.py"}),
        (
            "apply_patch",
            {
                "command": "*** Begin Patch\n*** Add File: docs.md\n+hooks/example.py\n*** End Patch"
            },
        ),
    ):
        _ = run_hook(
            tmp_path,
            "record",
            {
                "hook_event_name": "PostToolUse",
                "tool_name": tool,
                "tool_input": fields,
            },
        )
        assert run_hook(tmp_path, "finish", {"hook_event_name": "Stop"}) == {}
