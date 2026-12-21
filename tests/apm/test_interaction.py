"""Exercise APM terminal input and discovery links in isolated directories."""

import fcntl
import os
import pty
import select
import shlex
import shutil
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from pathlib import Path

from typing_extensions import override

SOURCE = (
    Path(__file__).resolve().parents[2]
    / "home/dot_config/fish/exact_conf.d/99-apm.fish"
)
FISH = shutil.which("fish")


def claim_terminal():
    os.setsid()
    _ = fcntl.ioctl(0, termios.TIOCSCTTY, 0)


@unittest.skipUnless(FISH, "fish is required")
class ApmInteractionTests(unittest.TestCase):
    def __init__(self, methodName: str = "runTest") -> None:
        super().__init__(methodName)
        self.root: Path
        self.sources: Path
        self.bin: Path
        self.selector: Path

    @override
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="apm-interaction-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sources = self.root / "dot_apm"
        self.sources.mkdir()
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name in ("base", "external", "internal"):
            _ = (self.sources / f"apm.{name}.yml").write_text(
                "dependencies:\n  apm: []\n"
            )
        self.selector = self.sources / "apm.environment"

    def selection_script(self, failed_gh: bool = False):
        if failed_gh:
            gh = self.bin / "gh"
            _ = gh.write_text("#!/bin/sh\nexit 1\n")
            gh.chmod(0o755)
        # Only the mock bin is visible: an installed gh cannot mask its absence.
        return f"""
source {shlex.quote(str(SOURCE))}
function chezmoi
    echo {shlex.quote(str(self.root))}
end
set -gx PATH {shlex.quote(str(self.bin))}
set -l paths (__apm-require-source-paths); or exit 1
test (count $paths) -eq 3
"""

    def run_terminal(self, script: str, answers: list[bytes]):
        master, slave = pty.openpty()
        try:
            with subprocess.Popen(
                [str(FISH), "--no-config", "-c", script],
                stdin=slave,
                stdout=slave,
                stderr=slave,
                # This standalone test runner starts no threads.
                preexec_fn=claim_terminal,  # noqa: PLW1509
            ) as process:
                output = b""
                sent = 0
                probing = False
                deadline = time.monotonic() + 10
                try:
                    while process.poll() is None:
                        if time.monotonic() >= deadline:
                            self.fail(f"Terminal timed out: {output!r}")
                        if select.select([master], [], [], 0.05)[0]:
                            output += os.read(master, 65536)
                        # Modes can change before the reader is ready for SIGINT.
                        # Wait for it to render ordinary input, then erase that
                        # input before sending the answer or cancellation key.
                        marker = f"__apm_ready_{sent}__".encode()
                        if (
                            sent < len(answers)
                            and output.count(b"Selection:") > sent
                            and not termios.tcgetattr(master)[3]
                            & (termios.ICANON | termios.ECHO)
                            and not probing
                        ):
                            _ = os.write(master, marker)
                            probing = True
                        if probing and marker in output:
                            _ = os.write(master, b"\x15" + answers[sent])
                            sent += 1
                            probing = False
                    return process.returncode, output
                finally:
                    if process.poll() is None:
                        process.kill()
                        _ = process.wait()
        finally:
            os.close(master)
            os.close(slave)

    def test_missing_gh_without_terminal_does_not_save(self):
        result = subprocess.run(
            [str(FISH), "--no-config", "-c", self.selection_script()],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"before running without terminal input", result.stderr)
        self.assertFalse(self.selector.exists())

    def test_manual_selection_without_gh(self):
        for answer, expected in ((b"1\r", "external"), (b"2\r", "internal")):
            with self.subTest(expected=expected):
                status, output = self.run_terminal(self.selection_script(), [answer])
                self.assertEqual(status, 0, output)
                self.assertEqual(self.selector.read_text(), expected + "\n")
                self.selector.unlink()

    def test_failed_gh_reprompts_after_invalid_selection(self):
        status, output = self.run_terminal(
            self.selection_script(failed_gh=True), [b"invalid\r", b"internal\r"]
        )
        self.assertEqual(status, 0, output)
        self.assertIn(b"Enter 1 (external) or 2 (internal).", output)
        self.assertEqual(self.selector.read_text(), "internal\n")

    def test_cancellation_does_not_save(self):
        for answer in (b"\x04", b"\x03"):
            with self.subTest(answer=answer):
                status, output = self.run_terminal(self.selection_script(), [answer])
                self.assertNotEqual(status, 0, output)
                self.assertFalse(self.selector.exists())

    def test_terminal_waits_for_reader_after_modes_change(self):
        # Expose the old readiness condition while the actual reader is absent.
        probe = """import signal, termios, time
signal.signal(signal.SIGINT, signal.SIG_IGN)
modes = termios.tcgetattr(0)
modes[3] &= ~(termios.ICANON | termios.ECHO)
termios.tcsetattr(0, termios.TCSANOW, modes)
time.sleep(0.2)
"""
        script = (
            "printf 'Selection: '\n"
            + shlex.quote(sys.executable)
            + " -c "
            + shlex.quote(probe)
            + "\nor exit $status\n"
            + "printf 'reader-started'\n"
            + "read --local --prompt-str '' selection; or exit 1\n"
            + "exit 0\n"
        )
        status, output = self.run_terminal(script, [b"\x03"])
        self.assertEqual(status, 1, output)
        self.assertIn(b"reader-started", output)

    def test_link_ownership_and_repeat_run(self):
        apm = self.root / "apm"
        skills = apm / ".agents/skills"
        agents = self.root / "agents"
        links = agents / "skills"
        skills.mkdir(parents=True)
        links.mkdir(parents=True)
        for name in ("new", "owned", "plugin", "broken"):
            (skills / name).mkdir()
        plugin = self.root / "plugin"
        plugin.mkdir()
        (links / "plugin").symlink_to(plugin)
        (links / "broken").symlink_to(self.root / "missing-plugin")
        (links / "owned").symlink_to(skills / "owned")
        (links / "alias").symlink_to(skills / "owned")
        (links / "stale").symlink_to(skills / "stale")
        # Redirect only the discovery root; never change the user's HOME.
        source = SOURCE.read_text().replace(
            'set -l agents_root "$HOME/.agents"',
            'set -l agents_root "$apm_test_agents"',
        )
        self.assertNotIn('set -l agents_root "$HOME/.agents"', source)
        script = (
            source
            + f"""
set -g __apm_home {shlex.quote(str(apm))}
set -g apm_test_agents {shlex.quote(str(agents))}
__apm-link-skills-to-agents
"""
        )
        for _ in range(2):
            result = subprocess.run(
                [str(FISH), "--no-config", "-c", script],
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((links / "plugin").readlink(), plugin)
            self.assertEqual((links / "alias").readlink(), skills / "owned")
            self.assertEqual(
                (links / "broken").readlink(), self.root / "missing-plugin"
            )
            for name in ("new", "owned"):
                self.assertEqual((links / name).readlink(), skills / name)
            self.assertFalse((links / "stale").is_symlink())
        (skills / "local").mkdir()
        (links / "local").mkdir()
        marker = links / "local/SKILL.md"
        _ = marker.write_text("Local skill\n")
        result = subprocess.run(
            [str(FISH), "--no-config", "-c", script], capture_output=True, check=False
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(marker.read_text(), "Local skill\n")
        self.assertFalse((links / "local").is_symlink())

    def test_root_links_are_only_migrated_when_owned_by_apm(self):
        skills = self.root / "apm/.agents/skills"
        (skills / "owned").mkdir(parents=True)
        foreign = self.root / "plugin-skills"
        (foreign / "plugin").mkdir(parents=True)
        marker = foreign / "plugin/SKILL.md"
        _ = marker.write_text("Plugin skill\n")
        agents = self.root / ".agents"
        agents.mkdir()
        link = agents / "skills"
        for target, owned in (
            (foreign, False),
            (self.root / "missing-plugin-skills", False),
            (skills, True),
            (Path("../apm/.agents/skills"), True),
        ):
            with self.subTest(target=target):
                if link.is_dir() and not link.is_symlink():
                    shutil.rmtree(link)
                else:
                    link.unlink(missing_ok=True)
                link.symlink_to(target, target_is_directory=True)
                for _ in range(2):
                    result = subprocess.run(
                        [
                            str(FISH),
                            "--no-config",
                            "-c",
                            'source "$argv[1]"; set -g __apm_home "$HOME/apm"; __apm-link-skills-to-agents',
                            str(SOURCE),
                        ],
                        env={**os.environ, "HOME": str(self.root)},
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(
                        result.returncode, 0 if owned else 1, result.stderr
                    )
                    self.assertEqual(marker.read_text(), "Plugin skill\n")
                    if owned:
                        self.assertFalse(link.is_symlink())
                        self.assertEqual((link / "owned").readlink(), skills / "owned")
                    else:
                        self.assertTrue(link.is_symlink())
                        self.assertEqual(link.readlink(), target)


if __name__ == "__main__":
    _ = unittest.main()
