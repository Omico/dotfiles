"""Render the APM Fish helper with an isolated machine configuration."""

from pathlib import Path

from tests.chezmoi.support import ROOT, render_script


def render_apm(root: Path, environment: str = "external") -> Path:
    source = ROOT / "home/dot_config/fish/exact_conf.d/99-apm.fish.tmpl"
    config = root / "chezmoi.toml"
    _ = config.write_text(f'[data]\nenvironment = "{environment}"\n')
    rendered = root / "99-apm.fish"
    _ = rendered.write_text(render_script(source, config, {}))
    return rendered
