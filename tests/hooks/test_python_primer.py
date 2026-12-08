"""The Python primer hook records edits and reminds each client once."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "hooks" / "python_primer.py"


def run_hook(tmp_path, mode, payload):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), mode],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=False,
        env={**os.environ, "PYTHON_PRIMER_STATE": str(tmp_path / "state.json")},
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_cursor_stop_reminds_until_the_primer_checks_succeed(tmp_path):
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


def test_format_check_does_not_count_as_ruff_check(tmp_path):
    run_hook(
        tmp_path,
        "record",
        {"hook_event_name": "afterFileEdit", "file_path": "tests/hooks/a.py"},
    )
    run_hook(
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


def test_failed_check_does_not_clear_the_reminder(tmp_path):
    run_hook(
        tmp_path,
        "record",
        {"hook_event_name": "afterFileEdit", "file_path": "hooks/python_primer.py"},
    )
    run_hook(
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


def test_codex_stop_blocks_with_the_same_instruction(tmp_path):
    run_hook(
        tmp_path,
        "record",
        {"hook_event_name": "PostToolUse", "tool_name": "apply_patch", "path": "a.py"},
    )
    blocked = run_hook(tmp_path, "finish", {"hook_event_name": "Stop"})
    assert blocked["decision"] == "block"
    assert "docs/src/project-primer/python.md" in blocked["reason"]


def test_aborted_stop_and_non_python_edits_stay_quiet(tmp_path):
    assert (
        run_hook(tmp_path, "finish", {"hook_event_name": "stop", "status": "aborted"})
        == {}
    )
    run_hook(
        tmp_path,
        "record",
        {"hook_event_name": "afterFileEdit", "file_path": "docs/src/index.md"},
    )
    assert run_hook(tmp_path, "finish", {"hook_event_name": "stop"}) == {}


def test_reminder_stops_after_two_followups(tmp_path):
    run_hook(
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


def test_records_edits_and_checks_without_an_event_name(tmp_path):
    run_hook(tmp_path, "record", {"file_path": "tests/hooks/a.py"})
    assert "followup_message" in run_hook(
        tmp_path, "finish", {"hook_event_name": "stop"}
    )
    run_hook(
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


def test_invalid_input_does_not_fail_the_hook(tmp_path):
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
