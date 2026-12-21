"""Verify help parsing, generation and Fish completion without Android."""

import os
import runpy
import shlex
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, TypedDict, cast
from unittest.mock import patch

from typing_extensions import override


class Help(TypedDict):
    commands: dict[str, str]
    options: dict[str, dict[str, str | bool]]


class Writer(Protocol):
    __globals__: dict[str, object]

    def __call__(self, binary: str, output: Path) -> None: ...


class Api(TypedDict):
    write_completion: Writer
    parse_help: Callable[[str], Help]
    path_kind: Callable[[str, str], str]


ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "scripts/android-fish-completions.py"

ROOT_HELP = """Usage: android [COMMAND]
  -h, --help  Show help
      --sdk=PARAM  Path to the Android SDK
Commands:
  skills  Manage skills with descriptions
          continued on another line
  describe  Describe a project
"""
GROUP_HELP = """Usage: android skills [COMMAND]
Options:
  -h, --help  Show help
      --sdk=PARAM  Path to the Android SDK
Commands:
  add  Install a skill
"""
LEAF_HELP = """Usage: android skills add [OPTIONS]
Options:
      --all  Install all skills
      --agent=PARAM  Select agents.
                     Defaults to all detected agents
      --project=PARAM  Path to a project root
  -o, --output=PARAM  Path to the output directory
      --screenshot=PARAM  A screenshot captured with `android screen capture
                          -a` to inspect
  -h, --help  Show help
android options:
      --sdk=PARAM  Path to the Android SDK
"""
DESCRIBE_HELP = """Usage: android describe [OPTIONS] <path>
Options:
  -h, --help  Show help
      --project_dir=PARAM
                   The project directory to describe
Positional Parameters:
  <path>  Path to a file
          relative to the working directory
"""


FISH = shutil.which("fish")


@unittest.skipUnless(FISH, "fish is required")
class GenerationTests(unittest.TestCase):
    def __init__(self, methodName: str = "runTest") -> None:
        super().__init__(methodName)
        self.api: Api
        self.root: Path
        self.output: Path
        self.broken: bool
        self.calls: list[list[str]]
        self.context_help: dict[tuple[str, ...], str]

    @override
    def setUp(self) -> None:
        self.api = cast(Api, cast(object, runpy.run_path(str(HELPER))))
        temp = tempfile.TemporaryDirectory(prefix="android-completion-tests-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "completions/android.fish"
        self.broken = False
        self.calls = []
        self.context_help = {
            (): ROOT_HELP,
            ("skills",): GROUP_HELP,
            ("skills", "add"): LEAF_HELP,
            ("describe",): DESCRIBE_HELP,
        }
        namespace = self.api["write_completion"].__globals__
        self.addCleanup(namespace.__setitem__, "invoke", namespace["invoke"])
        namespace["invoke"] = self.invoke

    def invoke(self, _binary: str, args: list[str]):
        self.calls.append(args)
        if args[-1] == "--help":
            if self.broken:
                return "Unknown help layout"
            return self.context_help[tuple(args[:-1])]
        self.fail(f"Unexpected functional command: {args}")

    def generate(self):
        self.api["write_completion"]("/fake/android", self.output)

    def run_fish(self, script: str, *, env: dict[str, str] | None = None):
        result = subprocess.run(
            [str(FISH), "--no-config", "-c", script],
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout

    def test_multiline_help_and_option_examples_are_parsed(self):
        root = self.api["parse_help"](ROOT_HELP)
        self.assertEqual(
            root["commands"]["skills"],
            "Manage skills with descriptions continued on another line",
        )
        leaf = self.api["parse_help"](LEAF_HELP)
        self.assertEqual(
            leaf["options"]["--agent"]["description"],
            "Select agents. Defaults to all detected agents",
        )
        self.assertNotIn("-a", leaf["options"])
        self.assertEqual(
            leaf["options"]["--screenshot"]["description"],
            "A screenshot captured with `android screen capture -a` to inspect",
        )
        self.assertEqual(leaf["options"]["-h"], leaf["options"]["--help"])
        self.assertEqual(
            self.api["parse_help"](DESCRIBE_HELP)["options"]["--project_dir"][
                "path_kind"
            ],
            "directory",
        )

    def test_each_invocation_rebuilds_without_version_probes(self):
        self.generate()
        self.assertEqual(len(self.calls), 4)
        self.context_help[("skills", "add")] = LEAF_HELP.replace(
            "Install all skills", "Install every skill"
        )
        self.generate()
        self.assertIn("Install every skill", self.output.read_text())
        self.assertEqual(len(self.calls), 8)

    def test_option_groups_preserve_context_specific_definitions(self):
        self.context_help[("skills",)] = GROUP_HELP.replace(
            "Options:\n", "Options:\n      --all  List all skills\n"
        )
        self.generate()
        for query, expected in [
            ("android skills --all", "--all\tList all skills"),
            ("android skills add --all", "--all\tInstall all skills"),
        ]:
            with self.subTest(query=query):
                result = self.run_fish(
                    f"source {shlex.quote(str(self.output))}; complete -C {shlex.quote(query)}"
                )
                self.assertIn(expected, result)
        result = self.run_fish(
            f"source {shlex.quote(str(self.output))}; complete -C 'android describe --sdk'"
        )
        self.assertEqual(result, "")

    def test_failed_generation_preserves_previous_file(self):
        self.generate()
        original = self.output.read_bytes()
        self.broken = True
        with self.assertRaises(ValueError):
            self.generate()
        self.assertEqual(self.output.read_bytes(), original)

    def test_syntax_check_failure_preserves_file_and_cleans_temporary(self):
        self.generate()
        before = self.output.read_bytes()
        with (
            patch(
                "subprocess.run", side_effect=subprocess.CalledProcessError(1, "fish")
            ),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            self.generate()
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_completion_runs_no_android_or_python_processes(self):
        self.generate()
        binaries = self.root / "bin"
        binaries.mkdir()
        log = self.root / "calls"
        for name in ("android", "python3"):
            executable = binaries / name
            _ = executable.write_text(
                f"#!/bin/sh\nprintf '%s\\n' {name} >> {shlex.quote(str(log))}\nexit 9\n"
            )
            executable.chmod(0o755)
        script = f"source {shlex.quote(str(self.output))}\n"
        for query in (
            "android ",
            "android skills add --",
            'android --sdk "SDK with spaces" skills add --ag',
        ):
            script += f"complete -C {shlex.quote(query)}\n"
        text = self.run_fish(
            script, env={**os.environ, "PATH": f"{binaries}:/usr/bin:/bin"}
        )
        self.assertIn(
            "skills\tManage skills with descriptions continued on another line",
            text,
        )
        self.assertIn("--agent\tSelect agents. Defaults to all detected agents", text)
        self.assertFalse(
            log.exists(), "Opening shells and completing must not run Android or Python"
        )

    def test_path_parameters_complete_files_and_directories(self):
        self.generate()
        (self.root / "candidate directory").mkdir()
        _ = (self.root / "candidate-file.txt").write_text("")
        prefix = f"{self.root}/candidate"
        for arguments, kind in (
            ("--sdk ", "directory"),
            ("--sdk=", "directory"),
            ("describe --project_dir ", "directory"),
            ("describe ", "file"),
            ("skills add --project ", "directory"),
            ("skills add --agent ", "none"),
            ("skills add --screenshot ", "file"),
            ("skills add -o", "directory"),
            ("skills add -o ", "directory"),
            ("skills add --output=", "directory"),
            ("skills add --output ", "directory"),
        ):
            query = f"android {arguments}{prefix}"
            with self.subTest(query=query):
                result = self.run_fish(
                    f"source {shlex.quote(str(self.output))}; complete -C {shlex.quote(query)}"
                )
                if kind == "none":
                    self.assertEqual(result, "")
                    continue
                self.assertIn("candidate directory/", result)
                if kind == "file":
                    self.assertIn("candidate-file.txt", result)
                else:
                    self.assertNotIn("candidate-file.txt", result)

    def test_namespaces_and_directions_are_not_paths(self):
        self.assertEqual(
            self.api["path_kind"]("--dir=PARAM", "Direction to scroll"), ""
        )
        self.assertEqual(
            self.api["path_kind"](
                "--namespace=PARAM", "Namespace for Kotlin source files"
            ),
            "",
        )
