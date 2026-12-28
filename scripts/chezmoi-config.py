# /// script
# requires-python = ">=3.11"
# dependencies = ["tomlkit"]
# ///
"""Render an existing chezmoi data table without losing comments or local keys."""

import sys
from pathlib import Path

import tomlkit

path, section, environment = sys.argv[1:]
config = tomlkit.parse(Path(path).read_bytes())
data = config[section]
if isinstance(data.get("environment"), (dict, list)):
    sys.exit(
        "Move the existing data.environment table or array with chezmoi edit-config first."
    )
data["environment"] = environment
sys.stdout.write(tomlkit.dumps(config))
