"""Tests for macOS download source resolvers (Sparkle, direct URL, GitHub, JSON API, arch)."""

from __future__ import annotations

import json
import unittest
from collections.abc import Mapping
from pathlib import Path

from equip.catalog.loader import default_packages_dir, load_package
from equip.errors import EquipError
from equip.providers.darwin.sources import (
    DEFAULT_SOURCE_REGISTRY,
    DirectUrlConfig,
    DirectUrlSourceResolver,
    GitHubSourceResolver,
    JsonSourceResolver,
    parse_sparkle_feed,
)
from equip.runtime import ArchName, Environment, UserPaths
from equip.spec.common import ArchMap
from equip.spec.darwin import (
    GitHubSpec,
    JsonSpec,
)

SAMPLE_APPCAST = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
  <channel>
    <title>Ghostty</title>
    <item>
      <sparkle:version>12214</sparkle:version>
      <sparkle:shortVersionString>1.2.3</sparkle:shortVersionString>
      <enclosure url="https://release.files.ghostty.org/1.2.3/Ghostty.dmg" sparkle:os="macos" />
    </item>
    <item>
      <sparkle:version>18457</sparkle:version>
      <sparkle:shortVersionString>1.4.0</sparkle:shortVersionString>
      <enclosure url="https://release.files.ghostty.org/1.4.0/Ghostty.dmg" sparkle:os="macos" />
      <sparkle:deltas>
        <enclosure url="https://release.files.ghostty.org/1.4.0/Ghostty.delta" sparkle:version="18457" />
      </sparkle:deltas>
    </item>
    <item>
      <sparkle:version>19000</sparkle:version>
      <sparkle:shortVersionString>1.5.0-beta.1</sparkle:shortVersionString>
      <enclosure url="https://release.files.ghostty.org/1.5.0-beta.1/Ghostty.dmg" sparkle:os="macos" />
    </item>
  </channel>
</rss>
"""


class SparkleSourceTests(unittest.TestCase):
    def test_selects_latest_stable_macos_enclosure_and_ignores_deltas(self) -> None:
        # Sparkle parser picks 1.4.0 over older 1.2.3, prerelease 1.5.0-beta.1, and delta enclosures.
        artifact = parse_sparkle_feed(SAMPLE_APPCAST)
        self.assertEqual(
            artifact.url, "https://release.files.ghostty.org/1.4.0/Ghostty.dmg"
        )
        self.assertEqual(artifact.archive_format, "dmg")
        self.assertEqual(artifact.version, "1.4.0")

    def test_filters_by_asset_glob(self) -> None:
        # Optional asset glob restricts selection to matching filenames.
        xml = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
  <channel>
    <item>
      <sparkle:shortVersionString>2.0.0</sparkle:shortVersionString>
      <enclosure url="https://example.com/App-x86_64.zip" />
      <enclosure url="https://example.com/App-arm64.dmg" />
    </item>
  </channel>
</rss>
"""
        artifact = parse_sparkle_feed(xml, asset_glob="*-arm64.dmg")
        self.assertEqual(artifact.url, "https://example.com/App-arm64.dmg")
        self.assertEqual(artifact.archive_format, "dmg")

    def test_ignores_commit_hash_short_versions_and_beta_channels(self) -> None:
        # Commit-hash shortVersionString like Ghostty's "663205b5 (2024-12-20)" and non-stable channels never outrank 1.4.0.
        xml = """<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
  <channel>
    <item>
      <sparkle:version>8346</sparkle:version>
      <sparkle:shortVersionString>663205b5 (2024-12-20)</sparkle:shortVersionString>
      <enclosure url="https://release.files.ghostty.org/0.1.4/ghostty-macos-universal.zip" />
    </item>
    <item>
      <sparkle:version>18457</sparkle:version>
      <sparkle:shortVersionString>1.4.0</sparkle:shortVersionString>
      <enclosure url="https://release.files.ghostty.org/1.4.0/Ghostty.dmg" />
    </item>
    <item>
      <sparkle:channel>beta</sparkle:channel>
      <sparkle:version>19999</sparkle:version>
      <sparkle:shortVersionString>2.0.0</sparkle:shortVersionString>
      <enclosure url="https://release.files.ghostty.org/2.0.0/Ghostty.dmg" />
    </item>
  </channel>
</rss>
"""
        artifact = parse_sparkle_feed(xml)
        self.assertEqual(
            artifact.url, "https://release.files.ghostty.org/1.4.0/Ghostty.dmg"
        )
        self.assertEqual(artifact.version, "1.4.0")


class DirectGitHubAndJsonSourceTests(unittest.TestCase):
    def _env(
        self,
        *,
        arch: ArchName = "arm64",
        fetcher=None,
        env_vars: Mapping[str, str] | None = None,
    ) -> Environment:
        base = Path("/tmp/equip-test")
        paths = UserPaths(
            home=base,
            bin_dir=base / ".local/bin",
            cache_dir=base / ".cache/equip",
            data_dir=base / ".local/share",
            config_dir=base / ".config/equip",
            applications_dir=base / "Applications",
        )
        return Environment(
            os_name="darwin",
            arch=arch,
            paths=paths,
            env=dict(env_vars or {}),
            fetch_text=fetcher or (lambda _url, _headers: ""),
        )

    def test_direct_url_supports_arch_table_and_template(self) -> None:
        # Direct URL supports shorthand arch mappings and {arch} template substitution.
        resolver = DirectUrlSourceResolver()
        cfg = resolver.parse(
            {
                "arm64": "https://example.com/App-arm64.dmg",
                "x86_64": "https://example.com/App-x64.dmg",
            },
            "test.url",
        )
        self.assertEqual(
            resolver.resolve(cfg, self._env(arch="arm64")).url,
            "https://example.com/App-arm64.dmg",
        )
        self.assertEqual(
            resolver.resolve(cfg, self._env(arch="x86_64")).url,
            "https://example.com/App-x64.dmg",
        )

        with self.assertRaises(EquipError):
            resolver.resolve(
                DirectUrlConfig(url="https://api2.cursor.sh/download/latest"),
                self._env(),
            )

    def test_section_format_applies_beside_url_and_arch_map_tables_still_resolve(
        self,
    ) -> None:
        # format is a sibling of url. Arch-keyed tables and arch_map tables stay intact.
        resolver = DirectUrlSourceResolver()
        with self.assertRaises(EquipError) as caught:
            resolver.parse(
                {
                    "url": "https://download.mozilla.org/?product=firefox-latest-ssl&os=osx",
                    "format": "dmg",
                },
                "test.url",
            )
        self.assertIn("beside 'url'", str(caught.exception))

        bound = DEFAULT_SOURCE_REGISTRY.parse(
            {
                "url": "https://download.mozilla.org/?product=firefox-latest-ssl&os=osx",
                "format": "dmg",
            },
            "firefox.toml [darwin]",
        )
        assert bound is not None
        artifact = bound.resolve(self._env())
        self.assertEqual(artifact.archive_format, "dmg")
        self.assertEqual(
            artifact.url,
            "https://download.mozilla.org/?product=firefox-latest-ssl&os=osx",
        )

        mapped = DEFAULT_SOURCE_REGISTRY.parse(
            {
                "url": {
                    "url": "https://example.com/{arch}/latest",
                    "arch_map": {"arm64": "aarch64", "x86_64": "x86_64"},
                },
                "format": "zip",
            },
            "demo.toml [darwin]",
        )
        assert mapped is not None
        mapped_artifact = mapped.resolve(self._env(arch="x86_64"))
        self.assertEqual(mapped_artifact.url, "https://example.com/x86_64/latest")
        self.assertEqual(mapped_artifact.archive_format, "zip")

    def test_catalog_extensionless_urls_use_section_format(self) -> None:
        # Checked-in packages whose URLs have no archive suffix declare format beside url.
        for package_id in ("firefox", "visual-studio-code"):
            pkg = load_package(default_packages_dir() / f"{package_id}.toml")
            spec = pkg.specs_for("darwin")["darwin-app"]
            artifact = spec.source.resolve(self._env())
            self.assertEqual(artifact.archive_format, "dmg", package_id)

    def test_grok_build_tracks_cask_arch_zip_and_cli_symlinks(self) -> None:
        # Grok Build follows the Homebrew cask: per-arch zip from the update feed, plus the grok-build symlink.
        pkg = load_package(default_packages_dir() / "grok-build.toml")
        spec = pkg.specs_for("darwin")["darwin-app"]
        self.assertEqual(spec.app_name, "Grok Build.app")
        self.assertEqual(
            [(entry.name, entry.mode, entry.target) for entry in spec.integrations.cli],
            [
                (
                    "grok-build",
                    "symlink",
                    "Contents/Resources/app/bin/grok-build",
                ),
            ],
        )

        def fake_fetch(url: str, headers: Mapping[str, str]) -> str:
            del headers
            token = "x64" if "darwin-x64" in url else "arm64"
            self.assertEqual(
                url,
                f"https://api2.cursor.sh/updates/api/update/darwin-{token}/cursor/0.0.0/stable",
            )
            return json.dumps(
                {
                    "url": f"https://downloads.cursor.com/production/c46d33c/darwin/{token}/Cursor-darwin-{token}.zip",
                    "name": "3.34.8",
                }
            )

        arm = spec.source.resolve(self._env(arch="arm64", fetcher=fake_fetch))
        self.assertTrue(arm.url.endswith("Cursor-darwin-arm64.zip"))
        artifact = spec.source.resolve(self._env(arch="x86_64", fetcher=fake_fetch))
        self.assertEqual(artifact.archive_format, "zip")
        self.assertEqual(artifact.version, "3.34.8")
        self.assertEqual(
            artifact.url,
            "https://downloads.cursor.com/production/c46d33c/darwin/x64/Cursor-darwin-x64.zip",
        )

    def test_github_release_matches_arch_specific_asset_and_forwards_token(
        self,
    ) -> None:
        # GitHub resolver selects architecture-specific asset globs and forwards bearer token.
        seen_headers: dict[str, str] = {}

        def fake_fetch(url: str, headers: Mapping[str, str]) -> str:
            self.assertEqual(
                url, "https://api.github.com/repos/rustdesk/rustdesk/releases/latest"
            )
            seen_headers.update(headers)
            return json.dumps(
                {
                    "tag_name": "v1.3.5",
                    "assets": [
                        {
                            "name": "rustdesk-1.3.5-x86_64.dmg",
                            "browser_download_url": "https://example.com/rustdesk-1.3.5-x86_64.dmg",
                        },
                        {
                            "name": "rustdesk-1.3.5-aarch64.dmg",
                            "browser_download_url": "https://example.com/rustdesk-1.3.5-aarch64.dmg",
                        },
                    ],
                }
            )

        resolver = GitHubSourceResolver()
        cfg = GitHubSpec(
            repo="rustdesk/rustdesk",
            asset=ArchMap(arm64="*aarch64.dmg", x86_64="*x86_64.dmg"),
        )
        artifact = resolver.resolve(
            cfg,
            self._env(arch="arm64", fetcher=fake_fetch, env_vars={"GH_TOKEN": "tok"}),
        )
        self.assertEqual(artifact.version, "1.3.5")
        self.assertEqual(artifact.url, "https://example.com/rustdesk-1.3.5-aarch64.dmg")
        self.assertEqual(seen_headers.get("Authorization"), "Bearer tok")

    def test_json_source_resolves_zed_api_and_nested_arch_paths(self) -> None:
        # JsonSourceResolver resolves both flat arch-templated APIs (Zed) and nested indexed paths (JetBrains).
        resolver = JsonSourceResolver()

        def fake_zed(url: str, _headers: Mapping[str, str]) -> str:
            self.assertEqual(
                url,
                "https://zed.dev/api/releases/latest?asset=zed&stable=1&os=macos&arch=aarch64",
            )
            return json.dumps(
                {
                    "version": "0.180.0",
                    "url": "https://zed.dev/releases/0.180.0/Zed-aarch64.dmg",
                }
            )

        zed_cfg = JsonSpec(
            url="https://zed.dev/api/releases/latest?asset=zed&stable=1&os=macos&arch={arch}",
            arch_map=ArchMap(arm64="aarch64", x86_64="x86_64"),
            url_path="url",
            version_path="version",
            format="dmg",
        )
        zed_art = resolver.resolve(zed_cfg, self._env(arch="arm64", fetcher=fake_zed))
        self.assertEqual(zed_art.version, "0.180.0")
        self.assertEqual(
            zed_art.url, "https://zed.dev/releases/0.180.0/Zed-aarch64.dmg"
        )

        def fake_jb(_url: str, _headers: Mapping[str, str]) -> str:
            return json.dumps(
                {
                    "TBA": [
                        {
                            "version": "2.5.0",
                            "downloads": {
                                "macM1": {
                                    "link": "https://jb.example/toolbox-arm64.dmg"
                                },
                                "mac": {"link": "https://jb.example/toolbox-x64.dmg"},
                            },
                        }
                    ]
                }
            )

        jb_cfg = resolver.parse(
            {
                "url": "https://data.services.jetbrains.com/products/releases?code=TBA",
                "url_path": {
                    "arm64": "TBA.0.downloads.macM1.link",
                    "x86_64": "TBA.0.downloads.mac.link",
                },
                "version_path": "TBA.0.version",
            },
            "jetbrains.json",
        )
        jb_art = resolver.resolve(jb_cfg, self._env(arch="x86_64", fetcher=fake_jb))
        self.assertEqual(jb_art.version, "2.5.0")
        self.assertEqual(jb_art.url, "https://jb.example/toolbox-x64.dmg")
