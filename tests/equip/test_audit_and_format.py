"""Tests for multi-platform auto_updates, canonical TOML formatting, and `equip audit`."""

from __future__ import annotations

import io
import plistlib
import tempfile
import tomllib
import unittest
from pathlib import Path

from equip.audit import AuditOptions, audit_packages
from equip.catalog.documents import (
    ManifestDocument,
    PackageDocument,
)
from equip.catalog.formatter import format_package_toml
from equip.catalog.loader import default_packages_dir, load_package
from equip.catalog.models import ManifestEntry
from equip.catalog.schema import (
    build_manifest_schema,
    build_package_schema,
    default_schemas_dir,
    render_schema_json,
)
from equip.cli import run
from equip.engine import EquipEngine
from equip.errors import EquipError
from equip.runtime import Environment, UserPaths
from jsonschema import Draft202012Validator
from pydantic import ValidationError


class AutoUpdatesInheritanceTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="equip-auto-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_top_level_auto_updates_shared_and_overridable_per_os(self) -> None:
        # Top-level auto_updates applies to every OS unless explicitly overridden in a platform section.
        pkg_path = self.root / "demo.toml"
        pkg_path.write_text(
            (
                'name = "Demo"\n'
                "auto_updates = true\n\n"
                "[darwin]\n"
                'url = "https://example.com/Demo.dmg"\n\n'
                "[linux]\n"
                "auto_updates = false\n"
                'apt = "demo"\n\n'
                "[windows]\n"
                'winget = "Demo.App"\n'
            ),
            encoding="utf-8",
        )
        pkg = load_package(pkg_path)
        self.assertTrue(pkg.auto_updates_for("darwin"))
        self.assertFalse(pkg.auto_updates_for("linux"))
        self.assertTrue(pkg.auto_updates_for("windows"))

    def test_update_plan_skips_when_effective_auto_updates_is_true(self) -> None:
        # Adoption does not override an application's self-update policy.
        pkg_path = self.root / "demo.toml"
        pkg_path.write_text(
            'name = "Demo"\nauto_updates = true\n[darwin]\nurl = "https://example.com/Demo.dmg"\n',
            encoding="utf-8",
        )
        pkg = load_package(pkg_path)
        paths = UserPaths(
            home=self.root,
            bin_dir=self.root / ".local/bin",
            cache_dir=self.root / ".cache/equip",
            data_dir=self.root / ".local/share",
            config_dir=self.root / ".config/equip",
            applications_dir=self.root / "Applications",
        )
        app_path = paths.applications_dir / "Demo.app"
        (app_path / "Contents").mkdir(parents=True)
        (app_path / "Contents/Info.plist").write_bytes(
            plistlib.dumps({"CFBundleShortVersionString": "1.0.0"})
        )
        env = Environment(os_name="darwin", paths=paths)
        engine = EquipEngine(env)
        adopted = engine.adopt([pkg])
        self.assertEqual(adopted[0].state, "adopted")
        plan = engine.plan("update", [pkg])
        self.assertEqual(len(plan.items), 1)
        self.assertEqual(plan.items[0].action, "skip")
        self.assertEqual(plan.items[0].detail, "auto-updates")


class FormatterTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="equip-format-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_formats_keys_in_canonical_order_and_is_idempotent(self) -> None:
        # Formatter reorders top-level, platform, linux, and completions keys canonically and preserves comments.
        messy = (
            "# Package header\n"
            'description = "Example tool"\n'
            'name = "Example"\n'
            "auto_updates = true\n\n"
            "[linux]\n"
            'dnf = "example"\n'
            'apt = "example"\n'
            "auto_updates = false\n"
            'snap = { classic = true, package = "example", channel = "edge" }\n\n'
            "[darwin]\n"
            'url = "https://example.com/Example.dmg"\n\n'
            "[darwin.completions]\n"
            'zsh = "Contents/Resources/_example"\n'
            'bash = "Contents/Resources/example.bash"\n'
        )
        once = format_package_toml(messy)
        twice = format_package_toml(once)
        self.assertEqual(once, twice)
        self.assertTrue(once.startswith('# Package header\n\nname = "Example"\n'))
        self.assertLess(once.index("[darwin]"), once.index("[linux]"))
        self.assertLess(once.index('apt = "example"'), once.index('dnf = "example"'))
        self.assertIn(
            'snap = { package = "example", channel = "edge", classic = true }', once
        )
        self.assertLess(
            once.index('bash = "Contents/Resources/example.bash"'),
            once.index('zsh = "Contents/Resources/_example"'),
        )

    def test_pads_inline_tables_and_uses_two_space_string_arrays(self) -> None:
        # Standalone inline tables keep interior spaces, string arrays use two spaces, and pin tables stay compact.
        raw = (
            'name = "Ghostty"\n\n'
            "[darwin]\n"
            "manpages = [\n"
            '    "man/ghostty.1",\n'
            '    "man/ghostty.5",\n'
            "]\n\n"
            "[linux]\n"
            'snap = {package = "ghostty", classic = true}\n\n'
            "[linux.apt]\n"
            'package = "firefox"\n'
            "pin = [\n"
            '  {package = "*", pin = "origin example", priority = 1000},\n'
            '  {package = "firefox", pin = "release o=Ubuntu", priority = -1},\n'
            "]\n"
        )
        formatted = format_package_toml(raw)
        self.assertEqual(formatted, format_package_toml(formatted))
        self.assertIn('snap = { package = "ghostty", classic = true }', formatted)
        self.assertIn('  "man/ghostty.1",', formatted)
        self.assertNotIn('    "man/ghostty.1",', formatted)
        self.assertIn(
            '    {package = "*", pin = "origin example", priority = 1000},',
            formatted,
        )

    def test_flattens_url_format_table_and_omits_suffix_implied_format(self) -> None:
        # A url table that only adds format becomes a sibling field, unless the suffix already says so.
        nested = (
            'name = "Firefox"\n\n'
            "[darwin]\n"
            "auto_updates = true\n"
            'url = { url = "https://download.mozilla.org/?product=firefox-latest-ssl&os=osx", format = "dmg" }\n'
        )
        once = format_package_toml(nested)
        self.assertEqual(once, format_package_toml(once))
        self.assertIn(
            'url = "https://download.mozilla.org/?product=firefox-latest-ssl&os=osx"\n'
            'format = "dmg"\n',
            once,
        )
        self.assertLess(once.index('format = "dmg"'), once.index("auto_updates = true"))
        self.assertNotIn("url = {", once)

        suffixed = (
            'name = "Demo"\n\n'
            "[darwin]\n"
            'url = { url = "https://example.com/Demo.dmg", format = "dmg" }\n'
        )
        flat_suffix = format_package_toml(suffixed)
        self.assertEqual(flat_suffix, format_package_toml(flat_suffix))
        self.assertIn('url = "https://example.com/Demo.dmg"', flat_suffix)
        self.assertNotIn("format", flat_suffix)

        override = (
            'name = "Demo"\n\n'
            "[darwin]\n"
            'url = "https://example.com/Demo.dmg"\n'
            'format = "zip"\n'
        )
        kept = format_package_toml(override)
        self.assertEqual(tomllib.loads(kept)["darwin"]["format"], "zip")
        self.assertEqual(kept, format_package_toml(kept))

        arch_map = (
            'name = "Demo"\n\n'
            "[darwin]\n"
            'url = { format = "zip", url = "https://example.com/{arch}/latest", '
            'arch_map = { x86_64 = "x64", arm64 = "aarch64" } }\n'
        )
        hoisted = format_package_toml(arch_map)
        parsed = tomllib.loads(hoisted)
        self.assertEqual(parsed["darwin"]["format"], "zip")
        self.assertEqual(
            parsed["darwin"]["url"]["url"], "https://example.com/{arch}/latest"
        )
        self.assertNotIn("format", parsed["darwin"]["url"])
        self.assertEqual(
            parsed["darwin"]["url"]["arch_map"],
            {"arm64": "aarch64", "x86_64": "x64"},
        )
        self.assertIn(
            'arch_map = { arm64 = "aarch64", x86_64 = "x64" }',
            hoisted,
        )
        self.assertEqual(hoisted, format_package_toml(hoisted))

        json_source = (
            'name = "Zed"\n\n'
            "[darwin.json]\n"
            'url = "https://example.com/latest"\n'
            'url_path = "url"\n'
            'format = "dmg"\n'
        )
        formatted_json = format_package_toml(json_source)
        json_parsed = tomllib.loads(formatted_json)
        self.assertEqual(json_parsed["darwin"]["json"]["format"], "dmg")
        self.assertNotIn("format", json_parsed["darwin"])
        self.assertEqual(formatted_json, format_package_toml(formatted_json))

        with self.assertRaises(EquipError):
            format_package_toml(
                'name = "Demo"\n\n'
                "[darwin]\n"
                'format = "zip"\n'
                'url = { url = "https://example.com/latest", format = "dmg" }\n'
            )

    def test_cli_fmt_check_and_write(self) -> None:
        # `equip format --check` exits 1 on unformatted files; `equip format` fixes them so `--check` passes.
        pkg_dir = self.root / "packages"
        pkg_dir.mkdir()
        target = pkg_dir / "demo.toml"
        target.write_text(
            'name = "Demo"\n[linux]\ndnf = "demo"\napt = "demo"\n',
            encoding="utf-8",
        )
        out, err = io.StringIO(), io.StringIO()
        code = run(
            ["--packages-dir", str(pkg_dir), "format", "--check"],
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 1)
        self.assertIn("would reformat demo.toml", err.getvalue())

        out2, err2 = io.StringIO(), io.StringIO()
        self.assertEqual(
            run(["--packages-dir", str(pkg_dir), "format"], stdout=out2, stderr=err2),
            0,
        )
        self.assertEqual(
            run(
                ["--packages-dir", str(pkg_dir), "format", "--check"],
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            ),
            0,
        )


class AuditTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="equip-audit-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.pkg_dir = self.root / "packages"
        self.pkg_dir.mkdir()
        self.paths = UserPaths(
            home=self.root,
            bin_dir=self.root / ".local/bin",
            cache_dir=self.root / ".cache/equip",
            data_dir=self.root / ".local/share",
            config_dir=self.root / ".config/equip",
            applications_dir=self.root / "Applications",
        )
        self.paths.applications_dir.mkdir(parents=True)

    def _env(self, *, probe_url=None, fetch_text=None) -> Environment:
        return Environment(
            os_name="darwin",
            arch="arm64",
            paths=self.paths,
            probe_url=probe_url or (lambda _url: 200),
            fetch_text=fetch_text or (lambda _url, _headers: ""),
        )

    def test_audits_all_files_without_stopping_on_first_broken_package(self) -> None:
        # One invalid TOML file does not prevent auditing subsequent packages.
        (self.pkg_dir / "bad.toml").write_text('name = "Bad"\n[linux]\nbogus = 1\n')
        (self.pkg_dir / "good.toml").write_text(
            'name = "Good"\ndescription = "Valid"\n\n[linux]\napt = "good"\n'
        )
        report = audit_packages(self.pkg_dir, self._env())
        self.assertFalse(report.ok)
        by_id = {r.package_id: r for r in report.results}
        self.assertFalse(by_id["bad"].ok)
        self.assertTrue(by_id["good"].ok)

    def test_strict_metadata_audit_reports_unresolved_choices(self) -> None:
        path = self.pkg_dir / "demo.toml"
        options = AuditOptions(strict=True, only_rules=frozenset({"metadata"}))
        for platform, providers, choice in (
            ("darwin", 'brew="demo"\ncask="demo"', "brew"),
            (
                "linux",
                'snap="demo"\nscript={url="https://example.org/install",check="demo"}',
                "snap",
            ),
        ):
            base = f'name="Demo"\ndescription="Example"\n[{platform}]\n{providers}\n'
            path.write_text(base)
            result = audit_packages(self.pkg_dir, self._env(), options=options)
            self.assertFalse(result.ok)
            self.assertIn("recommended", result.results[0].errors[0].message)
            path.write_text(base + f'recommended="{choice}"\n')
            self.assertTrue(
                audit_packages(self.pkg_dir, self._env(), options=options).ok
            )

    def test_arch_coverage_detects_missing_x86_64_entry(self) -> None:
        # Auditing across all arches catches darwin.url tables missing x86_64.
        (self.pkg_dir / "arm-only.toml").write_text(
            (
                'name = "ArmOnly"\n'
                'description = "Missing x86_64"\n'
                "auto_updates = true\n\n"
                "[darwin]\n"
                'url = { arm64 = "https://example.com/App-arm64.dmg" }\n'
            ),
            encoding="utf-8",
        )
        report = audit_packages(self.pkg_dir, self._env())
        self.assertFalse(report.ok)
        self.assertTrue(
            any(f.rule == "arch_coverage" for f in report.results[0].errors)
        )

    def test_strict_escalates_style_and_metadata_warnings_and_fix_reformats(
        self,
    ) -> None:
        # Style/metadata findings are warnings by default, errors under --strict, and auto-fixed by --fix.
        (self.pkg_dir / "messy.toml").write_text(
            'name = "Messy"\n[linux]\ndnf = "messy"\napt = "messy"\n',
            encoding="utf-8",
        )
        loose = audit_packages(self.pkg_dir, self._env(), options=AuditOptions())
        self.assertTrue(loose.ok)
        self.assertTrue(any(f.rule == "style" for f in loose.results[0].warnings))
        self.assertTrue(any(f.rule == "metadata" for f in loose.results[0].warnings))

        strict = audit_packages(
            self.pkg_dir, self._env(), options=AuditOptions(strict=True)
        )
        self.assertFalse(strict.ok)

        fixed = audit_packages(
            self.pkg_dir,
            self._env(),
            options=AuditOptions(fix=True, only_rules=frozenset({"schema", "style"})),
        )
        self.assertTrue(fixed.ok)
        self.assertTrue(fixed.results[0].fixed)

    def test_installed_bundle_rule_catches_missing_cli_target_inside_app(self) -> None:
        # When an .app is installed locally, broken cli/manpages/completions paths fail audit.
        app_path = self.paths.applications_dir / "Demo.app"
        (app_path / "Contents/MacOS").mkdir(parents=True)
        (app_path / "Contents/Info.plist").write_bytes(
            plistlib.dumps({"CFBundleShortVersionString": "1.0.0"})
        )
        (self.pkg_dir / "demo.toml").write_text(
            (
                'name = "Demo"\n'
                'description = "Installed demo"\n'
                "auto_updates = true\n\n"
                "[darwin]\n"
                'url = "https://example.com/Demo.dmg"\n\n'
                "[darwin.cli.demo]\n"
                'mode = "symlink"\n'
                'target = "Contents/MacOS/missing-binary"\n'
            ),
            encoding="utf-8",
        )
        report = audit_packages(self.pkg_dir, self._env())
        self.assertFalse(report.ok)
        self.assertTrue(
            any(f.rule == "installed_bundle" for f in report.results[0].errors)
        )

    def test_online_source_and_manifest_rules(self) -> None:
        # Online rule probes resolved URLs via env.probe_url and manifest rule flags dangling IDs.
        (self.pkg_dir / "demo.toml").write_text(
            (
                'name = "Demo"\n'
                'description = "Online demo"\n'
                "auto_updates = true\n\n"
                "[darwin]\n"
                'url = "https://example.com/Demo.dmg"\n'
            ),
            encoding="utf-8",
        )
        probed: list[str] = []

        def fake_probe(url: str) -> int:
            probed.append(url)
            raise EquipError(f"URL '{url}' returned HTTP 404.")

        report = audit_packages(
            self.pkg_dir,
            self._env(probe_url=fake_probe),
            manifest={"ghost": ManifestEntry(package_id="ghost", enabled=True)},
            options=AuditOptions(online=True),
        )
        self.assertEqual(probed, ["https://example.com/Demo.dmg"])
        self.assertFalse(report.ok)
        self.assertTrue(
            any(f.rule == "online_source" for f in report.results[0].errors)
        )
        self.assertTrue(any(f.rule == "manifest" for f in report.manifest_findings))

    def test_online_source_skips_unexpanded_rpm_variables(self) -> None:
        (self.pkg_dir / "fish.toml").write_text(
            """\
name = "fish"
description = "fish"

[linux.dnf]
package = "fish"

[linux.dnf.repo]
name = "fish"
baseurl = "https://example.com/Fedora_$releasever/"
gpgkey = "https://example.com/Fedora_$releasever/repomd.xml.key"
""",
            encoding="utf-8",
        )
        probed: list[str] = []

        def fake_probe(url: str) -> int:
            probed.append(url)
            raise EquipError(f"URL '{url}' returned HTTP 404.")

        report = audit_packages(
            self.pkg_dir,
            self._env(probe_url=fake_probe),
            options=AuditOptions(online=True),
        )
        self.assertEqual(probed, [])
        self.assertTrue(report.ok)

    def test_cli_audit_single_package_and_unknown_rule_rejection(self) -> None:
        # `equip audit demo` checks one package; invalid --only rules fail with exit 1.
        (self.pkg_dir / "demo.toml").write_text(
            'name = "Demo"\ndescription = "Demo"\n\n[linux]\napt = "demo"\n',
            encoding="utf-8",
        )
        out, err = io.StringIO(), io.StringIO()
        code = run(
            ["--packages-dir", str(self.pkg_dir), "audit", "demo"],
            env=self._env(),
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 0)
        self.assertIn("ok    demo", out.getvalue())

        out2, err2 = io.StringIO(), io.StringIO()
        code2 = run(
            ["--packages-dir", str(self.pkg_dir), "audit", "--only", "nonexistent"],
            env=self._env(),
            stdout=out2,
            stderr=err2,
        )
        self.assertEqual(code2, 1)
        self.assertIn("Unknown audit rule", err2.getvalue())


class SchemaTests(unittest.TestCase):
    def test_schema_and_loader_require_recommended_provider(self) -> None:
        validator = Draft202012Validator(build_package_schema())
        for platform, backend, good, bad in (
            ("linux", {"apt": "demo"}, "apt", "snap"),
            ("darwin", {"brew": "demo"}, "brew", "darwin-app"),
            ("darwin", {"url": "https://example.org/demo.dmg"}, "darwin-app", "cask"),
        ):
            for recommendation in (None, good, bad):
                section = dict(backend)
                if recommendation:
                    section["recommended"] = recommendation
                doc = {"name": "Demo", platform: section}
                self.assertEqual(validator.is_valid(doc), recommendation != bad)
                if recommendation == bad:
                    with self.assertRaises(ValidationError):
                        PackageDocument.model_validate(doc)
                else:
                    PackageDocument.model_validate(doc)

    def test_committed_json_schemas_match_generated_definitions(self) -> None:
        # Checked-in equip/schemas/*.schema.json must stay in sync with schema.py and use $defs/$ref without TOML-invalid null branches.
        schemas_dir = default_schemas_dir()
        pkg_schema = build_package_schema()
        manifest_schema = build_manifest_schema()
        pkg_text = render_schema_json(pkg_schema)
        manifest_text = render_schema_json(manifest_schema)

        self.assertEqual(
            (schemas_dir / "package.schema.json").read_text(encoding="utf-8"),
            pkg_text,
        )
        self.assertEqual(
            (schemas_dir / "manifest.schema.json").read_text(encoding="utf-8"),
            manifest_text,
        )
        self.assertIn("$defs", pkg_schema)
        self.assertIn('"$ref": "#/$defs/DarwinSpec"', pkg_text)
        self.assertIn('"$ref": "#/$defs/NativeEntry"', pkg_text)
        self.assertIn('"$ref": "#/$defs/DarwinDirectSource"', pkg_text)
        self.assertIn('"$ref": "#/$defs/OsName"', manifest_text)
        self.assertIn('"$ref": "#/$defs/ManifestEntry"', manifest_text)
        self.assertNotIn('"type": "null"', pkg_text)
        self.assertNotIn('"type": "null"', manifest_text)
        self.assertIn('"uniqueItems": true', manifest_text)
        self.assertEqual(pkg_schema["$defs"]["WindowsSpec"]["required"], ["winget"])
        self.assertIn("anyOf", pkg_schema["$defs"]["LinuxSpec"])
        self.assertIn("dependentSchemas", pkg_schema["$defs"]["DarwinSpec"])
        self.assertIn("anyOf", pkg_schema["$defs"]["JsonSpec"])
        self.assertEqual(
            pkg_schema["$defs"]["DarwinSpec"]["dependentSchemas"]["format"],
            {"required": ["url"]},
        )
        self.assertNotIn("format", pkg_schema["$defs"]["UrlSpec"]["properties"])

    def test_darwin_format_is_a_section_field(self) -> None:
        # format sits beside url. A nested url table may carry arch_map, not format.
        doc = PackageDocument.model_validate(
            {
                "name": "Firefox",
                "darwin": {
                    "url": "https://download.mozilla.org/?product=firefox-latest-ssl&os=osx",
                    "format": "dmg",
                },
            }
        )
        assert doc.darwin is not None
        self.assertEqual(doc.darwin.format, "dmg")
        PackageDocument.model_validate(
            {
                "name": "Demo",
                "darwin": {
                    "url": {
                        "url": "https://example.com/{arch}/App.dmg",
                        "arch_map": {"arm64": "aarch64", "x86_64": "x86_64"},
                    }
                },
            }
        )
        with self.assertRaises(ValidationError):
            PackageDocument.model_validate(
                {
                    "name": "Firefox",
                    "darwin": {
                        "url": {
                            "url": "https://download.mozilla.org/?product=firefox-latest-ssl&os=osx",
                            "format": "dmg",
                        }
                    },
                }
            )
        with self.assertRaises(ValidationError):
            PackageDocument.model_validate(
                {"name": "Firefox", "darwin": {"format": "dmg", "brew": "firefox"}}
            )

    def test_all_catalog_packages_and_sample_manifest_validate_against_models(
        self,
    ) -> None:
        # Every checked-in equip/packages/*.toml validates against PackageDocument and manifests validate against ManifestDocument.
        pkg_paths = sorted(default_packages_dir().glob("*.toml"))
        self.assertTrue(pkg_paths)
        for path in pkg_paths:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
            doc = PackageDocument.model_validate(raw)
            self.assertTrue(doc.name)

        ManifestDocument.model_validate(
            {
                "packages": {
                    "ghostty": True,
                    "zed": "latest",
                    "ripgrep": {"enabled": True, "os": ["darwin", "linux"]},
                }
            }
        )
        with self.assertRaises(ValidationError):
            ManifestDocument.model_validate(
                {"packages": {"ripgrep": {"os": ["darwin", "darwin"]}}}
            )

    def test_cli_schema_prints_valid_json(self) -> None:
        # `equip schema package` and `equip schema manifest` emit parseable JSON Schemas.
        for target in ("package", "manifest"):
            out, err = io.StringIO(), io.StringIO()
            code = run(["schema", target], stdout=out, stderr=err)
            self.assertEqual(code, 0)
            self.assertEqual(err.getvalue(), "")
            self.assertIn(
                "https://json-schema.org/draft/2020-12/schema", out.getvalue()
            )
