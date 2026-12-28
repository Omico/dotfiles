"""Exercise APM discovery links in isolated directories."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from typing_extensions import override

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tests.apm.support import render_apm

FISH = shutil.which("fish")


@unittest.skipUnless(FISH, "fish is required")
class ApmInteractionTests(unittest.TestCase):
    def __init__(self, methodName: str = "runTest") -> None:
        super().__init__(methodName)
        self.root: Path
        self.rendered: Path

    @override
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="apm-interaction-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.rendered = render_apm(self.root)

    def link_skills(self):
        return subprocess.run(
            [
                str(FISH),
                "--no-config",
                "-c",
                'source "$argv[1]"; set -g __apm_home "$HOME/apm"; __apm-link-skills-to-agents',
                str(self.rendered),
            ],
            env={**os.environ, "HOME": str(self.root)},
            capture_output=True,
            text=True,
            check=False,
        )

    def test_link_ownership_and_repeat_run(self):
        skills = self.root / "apm/.agents/skills"
        links = self.root / ".agents/skills"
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
        for _ in range(2):
            result = self.link_skills()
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
        result = self.link_skills()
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
                    result = self.link_skills()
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
