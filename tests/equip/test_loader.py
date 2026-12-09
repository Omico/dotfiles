"""Tests for catalog package and manifest TOML loading."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from equip.catalog.loader import load_manifest, load_package, load_packages
from equip.errors import EquipError

ROOT = Path(__file__).resolve().parents[2]


class PackageLoaderTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="equip-loader-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def write_file(self, rel_path: str, content: str) -> Path:
        path = self.root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_loads_all_repository_packages_cleanly(self) -> None:
        # Every package TOML checked into equip/packages validates cleanly.
        catalog = load_packages(ROOT / "equip/packages")
        self.assertIn("ghostty", catalog)
        self.assertIn("zed", catalog)
        self.assertIn("grok-build", catalog)
        self.assertIn("chatgpt", catalog)
        self.assertIn("ripgrep", catalog)

        ghostty = catalog["ghostty"]
        self.assertEqual(ghostty.name, "Ghostty")
        self.assertEqual(ghostty.provider_names_for("darwin"), ("darwin-app",))
        self.assertEqual(
            ghostty.provider_names_for("linux"),
            ("snap",),
        )

    def test_recommendations_are_scoped_to_declared_platform_providers(self) -> None:
        path = self.write_file(
            "packages/demo.toml",
            'name = "Demo"\n[linux]\napt = "demo"\nrecommended = "apt"\n'
            '[darwin]\nurl = "https://example.com/Demo.dmg"\nrecommended = "darwin-app"\n'
            '[windows]\nwinget = "Demo.Demo"\nrecommended = "winget"\n',
        )
        self.assertEqual(
            load_package(path).recommended_by_os,
            {"linux": "apt", "darwin": "darwin-app", "windows": "winget"},
        )
        for section in (
            '[linux]\napt = "demo"\nrecommended = "snap"',
            '[linux]\napt = "demo"\nrecommended = "unknown"',
            '[darwin]\nbrew = "demo"\nrecommended = "darwin-app"',
            '[darwin]\nbrew = "demo"\nrecommended = "cask"',
            '[windows]\nwinget = "Demo.Demo"\nrecommended = "apt"',
        ):
            with (
                self.subTest(section=section),
                self.assertRaisesRegex(EquipError, "recommended"),
            ):
                path.write_text(f'name = "Demo"\n{section}\n')
                load_package(path)

    def test_rejects_unknown_platform_fields(self) -> None:
        # Unknown keys in a platform table fail validation rather than being ignored.
        path = self.write_file(
            "packages/demo.toml",
            'name = "Demo"\n[linux]\napt = "demo"\nbogus = true\n',
        )
        with self.assertRaises(EquipError):
            load_package(path)

    def test_rejects_orphan_darwin_metadata_without_source(self) -> None:
        # Darwin app fields like manpages require a direct source, not just brew.
        path = self.write_file(
            "packages/demo.toml",
            'name = "Demo"\n[darwin]\nbrew = "demo"\nmanpages = ["Contents/Resources/demo.1"]\n',
        )
        with self.assertRaises(EquipError):
            load_package(path)

    def test_rejects_multiple_direct_sources(self) -> None:
        # A platform table cannot declare two direct download sources at once.
        path = self.write_file(
            "packages/demo.toml",
            (
                'name = "Demo"\n[darwin]\n'
                'sparkle = "https://example.com/appcast.xml"\n'
                'url = "https://example.com/demo.dmg"\n'
            ),
        )
        with self.assertRaises(EquipError):
            load_package(path)

    def test_rejects_escaping_cli_target_path(self) -> None:
        # Relative integration paths must not traverse outside the .app bundle.
        path = self.write_file(
            "packages/demo.toml",
            (
                'name = "Demo"\n[darwin]\n'
                'url = "https://example.com/demo.dmg"\n'
                '[darwin.cli.demo]\nmode = "symlink"\ntarget = "../outside"\n'
            ),
        )
        with self.assertRaises(EquipError):
            load_package(path)

    def test_load_packages_sorts_by_id(self) -> None:
        # Catalog directory loading returns packages deterministically sorted by ID.
        self.write_file("packages/zed.toml", 'name = "Zed"\n[linux]\napt = "zed"\n')
        self.write_file(
            "packages/alpha.toml", 'name = "Alpha"\n[linux]\napt = "alpha"\n'
        )
        catalog = load_packages(self.root / "packages")
        self.assertEqual(list(catalog), ["alpha", "zed"])


class ManifestLoaderTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="equip-manifest-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_parses_boolean_latest_and_os_filtered_entries(self) -> None:
        # Manifest supports true, false, "latest", and per-OS table filters.
        path = self.root / "equip.toml"
        path.write_text(
            (
                "[packages]\n"
                "ghostty = true\n"
                'ripgrep = "latest"\n'
                "disabled = false\n"
                'mac-only = { os = "darwin" }\n'
                'unix = { os = ["darwin", "linux"] }\n'
            ),
            encoding="utf-8",
        )
        entries = load_manifest(path)
        self.assertTrue(entries["ghostty"].applies_to("darwin"))
        self.assertTrue(entries["ripgrep"].applies_to("windows"))
        self.assertFalse(entries["disabled"].applies_to("darwin"))
        self.assertTrue(entries["mac-only"].applies_to("darwin"))
        self.assertFalse(entries["mac-only"].applies_to("linux"))
        self.assertTrue(entries["unix"].applies_to("linux"))
        self.assertFalse(entries["unix"].applies_to("windows"))

    def test_rejects_unsupported_manifest_version_pin_in_v1(self) -> None:
        # Non-'latest' version pins fail explicitly rather than being silently ignored.
        path = self.root / "equip.toml"
        path.write_text('[packages]\nghostty = "1.4.0"\n', encoding="utf-8")
        with self.assertRaises(EquipError):
            load_manifest(path)
