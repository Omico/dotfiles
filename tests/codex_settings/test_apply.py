"""Merge and publish selected Codex preferences."""

import importlib.util
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Protocol, cast, runtime_checkable
from unittest.mock import patch

from tomlkit.exceptions import ParseError
from tomlkit.toml_document import TOMLDocument
from typing_extensions import override

Field = tuple[str, ...]
Snapshot = tuple[bytes, os.stat_result | None]


@runtime_checkable
class Settings(Protocol):
    def parse(self, data: bytes) -> TOMLDocument: ...
    def plan(
        self,
        live: TOMLDocument,
        sources: Sequence[Mapping[str, object]],
        local: TOMLDocument,
    ) -> tuple[bytes, list[Field]]: ...
    def leaves(self, table: Mapping[str, object]) -> Iterator[tuple[Field, object]]: ...
    def read(self, path: Path, optional: bool = False) -> Snapshot: ...
    def identity(self, info: os.stat_result) -> tuple[int, ...]: ...
    def publish(
        self,
        path: Path,
        snapshot: Snapshot,
        candidate: bytes,
        inputs: list[tuple[Path, Snapshot]],
    ) -> Path | None: ...
    def unchanged(self, path: Path, snapshot: Snapshot) -> None: ...


ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location(
    "codex_settings", ROOT / "app-settings/codex/apply.py"
)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("Failed to load Codex settings helper")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
assert isinstance(module, Settings)
sync = module


def lookup(table: Mapping[str, object], path: Field) -> object:
    current: object = table
    for key in path:
        current = cast(Mapping[str, object], current)[key]
    return current


class MergeTests(unittest.TestCase):
    def merge(self, live: str, shared: str, local: str = ""):
        return sync.plan(
            sync.parse(live.encode()),
            [sync.parse(shared.encode())],
            sync.parse(local.encode()),
        )

    def test_leaf_updates_replace_selected_values(self):
        cases = (
            ("x=true\n", "x=1\n", {"x": 1}, [("x",)]),
            ('x=["a","b"]\n', 'x=["c"]\n', {"x": ["c"]}, [("x",)]),
            (
                "[desktop]\nsize=10\nkeep=true\n",
                "[desktop]\nsize=16\n",
                {"desktop": {"size": 16, "keep": True}},
                [("desktop", "size")],
            ),
            ('model="old"\n', 'model="new"\n', {"model": "new"}, [("model",)]),
        )
        for live, shared, expected, changed_paths in cases:
            with self.subTest(shared=shared):
                candidate, changed = self.merge(live, shared)
                self.assertEqual(sync.parse(candidate).unwrap(), expected)
                self.assertEqual(changed, changed_paths)
                self.assertEqual(
                    self.merge(candidate.decode(), shared), (candidate, [])
                )

    def test_live_table_shapes_keep_comments_and_siblings(self):
        shared = """[desktop]
codeFontSize = 16
[desktop.theme.colors]
accent = "blue"
"""
        lives = (
            "desktop = { codeFontSize = 14, local = true } # keep\nmodel = 42\n",
            "desktop.codeFontSize = 14 # keep\ndesktop.local = true\nmodel = 42\n",
            "desktop.codeFontSize = 14 # keep\nother = 1\ndesktop.local = true\nmodel = 42\n",
            'desktop.a = 14 # keep\nmodel = "local"\ndesktop.b = 15',
        )
        for live in lives:
            with self.subTest(live=live):
                candidate, _ = self.merge(live, shared)
                expected = sync.parse(live.encode()).unwrap()
                expected["desktop"]["codeFontSize"] = 16
                expected["desktop"]["theme"] = {"colors": {"accent": "blue"}}
                self.assertEqual(sync.parse(candidate).unwrap(), expected)
                self.assertIn(b"# keep", candidate)
                self.assertEqual(
                    self.merge(candidate.decode(), shared), (candidate, [])
                )

    def test_new_tables_merge_into_interleaved_dotted_keys(self):
        live = 'desktop.a = 14 # keep\nmodel = "local"\ndesktop.b = 15'
        candidate, _ = self.merge(live, "z = 1\n[plugins.demo]\nenabled = true\n")
        self.assertIn(b"# keep", candidate)
        self.assertEqual(
            sync.parse(candidate).unwrap(),
            {
                "desktop": {"a": 14, "b": 15},
                "model": "local",
                "z": 1,
                "plugins": {"demo": {"enabled": True}},
            },
        )

    def test_unselected_runtime_state_stays_local(self):
        live = """# Keep this header
model = "old" # Model comment
unknown = 17
[desktop]
codeFontSize = 12
future = "keep"
[desktop."open-in-target-preferences".perPath]
"/example/project" = "example-editor"
[marketplaces.local-only]
source = "keep-marketplace"
[mcp_servers.local-only]
url = "http://127.0.0.1:1234/stream"
[plugins."local-only@local"]
enabled = false
[hooks.state.example_hook]
trusted_hash = "sha256:example"
[model_providers.example_provider]
env_key = "EXAMPLE_PROVIDER_API_KEY"
"""
        candidate, changed = self.merge(
            live, 'model = "new"\n[desktop]\ncodeFontSize = 16\n'
        )
        expected = sync.parse(live.encode())
        expected["model"] = "new"
        expected["desktop"]["codeFontSize"] = 16
        self.assertEqual(sync.parse(candidate), expected)
        self.assertIn(b"# Keep this header", candidate)
        self.assertIn(b"# Model comment", candidate)
        self.assertEqual(set(changed), {("model",), ("desktop", "codeFontSize")})

    def test_selected_tables_keep_unselected_entries_and_siblings(self):
        cases = (
            (
                """[marketplaces.local-only]
source = "keep"
[marketplaces.sample]
source = "old"
ref = "dev"
last_revision = "abc"
extra = "keep"
""",
                """[marketplaces.sample]
source = "new"
ref = "main"
""",
                {
                    "marketplaces": {
                        "local-only": {"source": "keep"},
                        "sample": {
                            "source": "new",
                            "ref": "main",
                            "last_revision": "abc",
                            "extra": "keep",
                        },
                    }
                },
                {
                    ("marketplaces", "sample", "source"),
                    ("marketplaces", "sample", "ref"),
                },
            ),
            (
                """[mcp_servers.local-only]
url = "keep"
[mcp_servers.sample]
args = ["old"]
command = "tool"
startup_timeout_sec = 30
""",
                """[mcp_servers.sample]
args = ["pkg"]
command = "tool"
""",
                {
                    "mcp_servers": {
                        "local-only": {"url": "keep"},
                        "sample": {
                            "args": ["pkg"],
                            "command": "tool",
                            "startup_timeout_sec": 30,
                        },
                    }
                },
                {("mcp_servers", "sample", "args")},
            ),
            (
                """[plugins."local-only@local"]
enabled = true
[plugins."sample@sample"]
enabled = false
state = "local"
[plugins."a.b@c"]
enabled = false
note = "keep"
""",
                """[plugins."sample@sample"]
enabled = true
[plugins."a.b@c"]
enabled = true
""",
                {
                    "plugins": {
                        "local-only@local": {"enabled": True},
                        "sample@sample": {"enabled": True, "state": "local"},
                        "a.b@c": {"enabled": True, "note": "keep"},
                    }
                },
                {
                    ("plugins", "sample@sample", "enabled"),
                    ("plugins", "a.b@c", "enabled"),
                },
            ),
        )
        for live, shared, expected, changed_paths in cases:
            with self.subTest(shared=shared):
                candidate, changed = self.merge(live, shared)
                self.assertEqual(sync.parse(candidate).unwrap(), expected)
                self.assertEqual(set(changed), changed_paths)

    def test_release_and_empty_tables_keep_live_values(self):
        cases = (
            ('model = "local"\n', "", {"model": "local"}),
            ("[desktop]\nsize=12\n", "[desktop]\n", {"desktop": {"size": 12}}),
            (
                '[plugins."sample@sample"]\nenabled=true\nunknown="local"\n',
                '[plugins."sample@sample"]\n',
                {"plugins": {"sample@sample": {"enabled": True, "unknown": "local"}}},
            ),
            (
                '[marketplaces.sample]\nref="dev"\nsource="keep"\n',
                '[marketplaces.sample]\nsource="keep"\n',
                {"marketplaces": {"sample": {"ref": "dev", "source": "keep"}}},
            ),
            (
                'model="local"\n',
                '[desktop]\n[plugins."sample@sample"]\n',
                {"model": "local"},
            ),
        )
        for live, shared, expected in cases:
            with self.subTest(shared=shared):
                candidate, changed = self.merge(live, shared)
                self.assertEqual(sync.parse(candidate), expected)
                self.assertEqual(changed, [])
                self.assertEqual(
                    self.merge(candidate.decode(), shared), (candidate, [])
                )

    def test_preserve_keeps_live_values_and_absence(self):
        cases = (
            (
                'model="local"\nsize=12\n',
                'model="shared"\nnew=1\n',
                'preserve=[["model"],["new"]]\n',
                {"model": "local", "size": 12},
            ),
            (
                '[plugins."a.b@c"]\nenabled=false\nstate="local"\n',
                '[plugins."a.b@c"]\nenabled=true\n',
                'preserve=[["plugins","a.b@c","enabled"]]\n',
                {"plugins": {"a.b@c": {"enabled": False, "state": "local"}}},
            ),
        )
        for live, shared, local, expected in cases:
            with self.subTest(local=local):
                candidate, changed = self.merge(live, shared, local)
                self.assertEqual(sync.parse(candidate), expected)
                self.assertEqual(changed, [])

    def test_invalid_sources_fail(self):
        cases = (
            ("x=1", "x=2\n", "perserve=[]", ValueError),
            ("x=1", "x=2\n", "remove=[]", ValueError),
            ("x=1", "remove=[]\nx=2", "", ValueError),
            ("x=1", 'remove=[["x"]]\nx=2', "", ValueError),
            ("", "[settings]\nx=2\n", "", ValueError),
            ("", "preserve=[]\n", "", ValueError),
            ("x=1", "x=2\n", 'preserve=["x"]', ValueError),
            ("x=1", "x=2\n", "preserve=[[]]", ValueError),
            ("x=1", "x=2\n", 'preserve=[["x",""]]', ValueError),
            ("x=1", "[x]\ny=2", "", ValueError),
            ("[x]\ny=1", "x=2", "", ValueError),
            ("x = [", "x=1", "", ParseError),
        )
        for live, shared, local, error in cases:
            with self.subTest(shared=shared, local=local), self.assertRaises(error):
                _ = self.merge(live, shared, local)

    def test_unknown_toml_values_survive(self):
        candidate, _ = self.merge(
            "unknown=nan\ndate=1979-05-27T07:32:00Z\n", 'model="new"'
        )
        self.assertIn(b"unknown=nan", candidate)
        self.assertIn(b"date=1979-05-27T07:32:00Z", candidate)

    def test_managed_sources_reject_conflicts_and_control_fields(self):
        local = sync.parse(b'preserve=[["x"]]')
        for pair in (
            (b"x=1", b"x=1"),
            (b"x=1", b"x.y=1"),
            (b"x.y=1", b"x=1"),
            (b"x=1", b"preserve=[]"),
        ):
            sources = [sync.parse(text) for text in pair]
            with self.subTest(sources=pair), self.assertRaises(ValueError):
                _ = sync.plan(sync.parse(b""), sources, local)

    def test_checked_in_sources_own_selected_leaves_only(self):
        sources = [
            sync.parse((ROOT / f"app-settings/codex/settings.{name}.toml").read_bytes())
            for name in ("shared", "internal")
        ]
        shared, internal = (source.unwrap() for source in sources)
        for marketplace, plugin in (
            ("ars", "ars@ars"),
            ("cue", "cue@cue"),
            ("vale", "vita@vale"),
        ):
            self.assertNotIn(marketplace, shared["marketplaces"])
            self.assertTrue(internal["marketplaces"][marketplace]["source"])
            self.assertNotIn(plugin, shared["plugins"])
            self.assertIs(internal["plugins"][plugin]["enabled"], True)
        self.assertNotIn("apps", internal)
        self.assertNotIn("promptfoo@promptfoo", internal["plugins"])
        self.assertIs(shared["plugins"]["promptfoo@promptfoo"]["enabled"], True)

        fields = {
            key: value for source in sources for key, value in sync.leaves(source)
        }
        expected_apps = {
            ("apps", f"connector_openai_{app}", "enabled")
            for app in ("hotline", "safety_settings", "wallet")
        }
        self.assertEqual({path for path in fields if path[0] == "apps"}, expected_apps)
        for path in expected_apps:
            self.assertIs(fields[path], False)

        local_tables = {"hooks", "projects", "model_providers", "skills"}
        runtime_leaves = {"trusted_hash", "last_revision", "last_updated"}
        for path, value in fields.items():
            self.assertNotIn(path[0], local_tables)
            self.assertNotIn("/Users/", str(value))
            self.assertNotIn("127.0.0.1", str(value))
            self.assertFalse(runtime_leaves & set(path))

        live = """# local
local_only = 1
[hooks.state.example_hook]
trusted_hash = "sha256:example"
[marketplaces.local-only]
source = "keep-marketplace"
[mcp_servers.local-only]
command = "keep-mcp"
[plugins."local-only@local"]
enabled = false
"""
        candidate, _ = sync.plan(sync.parse(live.encode()), sources, sync.parse(b""))
        parsed = sync.parse(candidate).unwrap()
        self.assertIn(b"# local", candidate)
        self.assertEqual(parsed["local_only"], 1)
        self.assertEqual(
            lookup(parsed, ("hooks", "state", "example_hook", "trusted_hash")),
            "sha256:example",
        )
        self.assertEqual(
            lookup(parsed, ("marketplaces", "local-only", "source")),
            "keep-marketplace",
        )
        self.assertEqual(
            lookup(parsed, ("mcp_servers", "local-only", "command")), "keep-mcp"
        )
        self.assertEqual(
            lookup(parsed, ("plugins", "local-only@local", "enabled")), False
        )
        for path, value in fields.items():
            self.assertEqual(lookup(parsed, path), value)


class PublishTests(unittest.TestCase):
    def __init__(self, methodName: str = "runTest") -> None:
        super().__init__(methodName)
        self.directory: tempfile.TemporaryDirectory[str]
        self.target: Path

    @override
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.target = Path(self.directory.name) / "config.toml"
        _ = self.target.write_bytes(b"# local\nx=1\n")
        self.target.chmod(0o640)

    def test_backup_exact_and_modes_preserved(self):
        snapshot = sync.read(self.target)
        backup = sync.publish(self.target, snapshot, b"x=2\n", [])
        assert backup is not None
        self.assertEqual(backup.read_bytes(), snapshot[0])
        self.assertEqual(self.target.read_bytes(), b"x=2\n")
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o640)
        self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(backup.parent.stat().st_mode), 0o700)

    def test_concurrent_change_is_not_overwritten(self):
        snapshot = sync.read(self.target)
        _ = self.target.write_bytes(b"x=3\n")
        with self.assertRaises(ValueError):
            _ = sync.publish(self.target, snapshot, b"x=2\n", [])
        self.assertEqual(self.target.read_bytes(), b"x=3\n")

    def test_change_during_backup_is_not_overwritten(self):
        snapshot = sync.read(self.target)
        original = sync.unchanged
        calls: list[Path] = []

        def race(path: Path, prior: Snapshot):
            calls.append(path)
            if len(calls) == 2:
                _ = self.target.write_bytes(b"x=3\n")
            original(path, prior)

        with (
            patch.object(sync, "unchanged", side_effect=race),
            self.assertRaises(ValueError),
        ):
            _ = sync.publish(self.target, snapshot, b"x=2\n", [])
        self.assertEqual(self.target.read_bytes(), b"x=3\n")

    def test_input_change_aborts(self):
        shared = self.target.parent / "shared.toml"
        _ = shared.write_bytes(b"x=1\n")
        prior = sync.read(shared)
        _ = shared.write_bytes(b"x=2\n")
        with self.assertRaises(ValueError):
            _ = sync.publish(
                self.target, sync.read(self.target), b"x=2\n", [(shared, prior)]
            )
        self.assertEqual(self.target.read_bytes(), b"# local\nx=1\n")

    def test_symlink_and_hardlink_rejected(self):
        alias = self.target.parent / "alias"
        alias.symlink_to(self.target)
        with self.assertRaises(ValueError):
            _ = sync.read(alias)
        alias.unlink()
        os.link(self.target, alias)
        with self.assertRaises(ValueError):
            _ = sync.read(self.target)

    def test_new_file_private(self):
        self.target.unlink()
        self.assertIsNone(sync.publish(self.target, (b"", None), b"x=1\n", []))
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)


class CliTests(unittest.TestCase):
    @override
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        sources = self.home / "app-settings/codex"
        sources.mkdir(parents=True)
        self.helper = sources / "apply.py"
        _ = shutil.copyfile(ROOT / "app-settings/codex/apply.py", self.helper)
        self.shared = sources / "settings.shared.toml"
        _ = self.shared.write_text('model="new"\n')
        self.internal = sources / "settings.internal.toml"
        self.instructions = sources / "developer-instructions.txt"
        _ = self.instructions.write_text("Check the result.\n")
        self.live = self.home / "runtime/config.toml"

    def apply(self, *args: str, check: bool = True):
        return subprocess.run(
            [sys.executable, str(self.helper), *args],
            env={"HOME": str(self.home), "CODEX_HOME": str(self.live.parent)},
            capture_output=True,
            text=True,
            check=check,
        )

    def test_external_and_dry_run_leave_unmanaged_files_alone(self):
        args = ("--environment", "external")
        _ = self.internal.write_text("invalid TOML")
        _ = self.apply(*args, "--dry-run")
        self.assertFalse(self.live.parent.exists())
        _ = self.apply(*args)
        self.assertEqual(
            sync.parse(self.live.read_bytes()),
            {"model": "new", "developer_instructions": self.instructions.read_text()},
        )
        before = sync.identity(self.live.stat())
        _ = self.apply(*args)
        self.assertEqual(before, sync.identity(self.live.stat()))
        backups = self.live.parent / "settings-sync-backups"
        self.assertFalse(backups.exists())
        _ = self.shared.write_text('model="changed"\n')
        _ = self.apply(*args, "--dry-run")
        self.assertEqual(before, sync.identity(self.live.stat()))
        self.assertFalse(backups.exists())
        _ = self.apply(*args)
        self.assertEqual(sync.parse(self.live.read_bytes())["model"], "changed")
        (backup,) = backups.iterdir()
        self.assertEqual(sync.parse(backup.read_bytes())["model"], "new")

    def test_checked_in_instructions_apply_verbatim(self):
        sources = ROOT / "app-settings/codex"
        self.helper = sources / "apply.py"
        result = self.apply("--environment", "external", check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        live = tomllib.loads(self.live.read_text())
        expected = (sources / "developer-instructions.txt").read_bytes().decode("utf-8")
        self.assertEqual(live["developer_instructions"], expected)

    def test_instructions_only_edit_round_trips_and_reapplies_without_writes(self):
        args = ("--environment", "internal")
        _ = self.internal.write_text("private.x=1\n")
        _ = self.apply(*args)
        original = tomllib.loads(self.live.read_text())
        self.assertEqual(
            original["developer_instructions"], self.instructions.read_text()
        )
        text = 'Use """quotes""" and C:\\tools.\r\n[example]\nkey = "✓"\n'
        _ = self.instructions.write_bytes(text.encode())
        _ = self.apply(*args)
        self.assertEqual(
            tomllib.loads(self.live.read_text()),
            {**original, "developer_instructions": text},
        )
        before = sync.identity(self.live.stat())
        _ = self.apply(*args)
        self.assertEqual(before, sync.identity(self.live.stat()))

    def test_duplicate_instruction_source_fails_before_writing(self):
        _ = self.shared.write_text('developer_instructions="duplicate"\n')
        result = self.apply("--environment", "external", check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("developer_instructions", result.stderr)
        self.assertFalse(self.live.parent.exists())

    def test_preserve_keeps_local_instructions_or_their_absence(self):
        local = self.home / ".config/codex-settings/settings.local.toml"
        local.parent.mkdir(parents=True)
        _ = local.write_text('preserve=[["developer_instructions"]]\n')
        _ = self.apply("--environment", "external")
        self.assertNotIn("developer_instructions", sync.parse(self.live.read_bytes()))
        _ = self.live.write_text('developer_instructions="local"\n')
        _ = self.apply("--environment", "external")
        self.assertEqual(
            sync.parse(self.live.read_bytes()),
            {"model": "new", "developer_instructions": "local"},
        )

    def test_internal_honors_preserve_and_external_releases_internal_fields(self):
        _ = self.internal.write_text("private.x=1\nprivate.y=2\nprivate.z=3\n")
        local = self.home / ".config/codex-settings/settings.local.toml"
        local.parent.mkdir(parents=True)
        _ = local.write_text('preserve=[["private","y"], ["private","z"]]\n')
        self.live.parent.mkdir()
        _ = self.live.write_text("private.y=9\n")
        _ = self.apply("--environment", "internal")
        expected = {
            "model": "new",
            "private": {"x": 1, "y": 9},
            "developer_instructions": self.instructions.read_text(),
        }
        self.assertEqual(sync.parse(self.live.read_bytes()), expected)

        _ = self.internal.write_text("private.x=4\n")
        _ = self.shared.write_text('model="changed"\n')
        _ = self.apply("--environment", "external")
        self.assertEqual(
            sync.parse(self.live.read_bytes()), {**expected, "model": "changed"}
        )

    def test_invalid_selection_or_missing_internal_source_fails_before_writing(self):
        for args, reason in (
            ((), "--environment"),
            (("--environment", "home"), "--environment"),
            (("--environment", "internal"), "settings.internal.toml"),
        ):
            with self.subTest(args=args):
                result = self.apply(*args, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)
                self.assertFalse(self.live.parent.exists())


if __name__ == "__main__":
    _ = unittest.main()
