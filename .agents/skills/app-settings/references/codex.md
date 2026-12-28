# Codex settings

## Ownership

`app-settings/codex/settings.shared.toml` holds selected portable preferences for `$CODEX_HOME/config.toml` (default `~/.codex/config.toml`). Keys and tables use the same paths as the live file.

`app-settings/codex/settings.internal.toml` holds internal marketplaces and plugin preferences. Apply reads this file only for the `internal` machine environment.

Both environments read the shared TOML and `app-settings/codex/developer-instructions.txt`. Edit the root `developer_instructions` string only in that plain text file. Apply preserves the UTF-8 text and line breaks.

Selected marketplace, MCP server, and plugin tables follow the same leaf ownership. Providers, credentials, project trust, hooks, projects, comments, unknown fields, unselected marketplaces, unselected MCP servers, and runtime state stay local or APM-managed. Plugin tables select enablement. Installation stays local.

Machine overrides stay in the untracked file `~/.config/codex-settings/settings.local.toml`.

## Merge behavior

- **Leaf updates** — Each selected leaf overrides its live field. Arrays replace as a unit.
- **Empty tables** — Empty tables own no fields.
- **Siblings** — Unselected sibling fields and unselected marketplace, MCP, and plugin entries keep their live values.
- **Release** — Removing an assignment from either TOML source leaves its current value in place. Switching to `external` releases all internal fields without disabling plugins.
- **Preserve** — Exact leaf paths in local `preserve` keep their live values, including absence, and override updates from all sources. Each path segment is a literal key, including any dots within it.

## Source edits

- Change only requested leaves.
- Reject duplicate paths and table/scalar conflicts across sources.
- Check `preserve` in the local file before changing a managed leaf.

## Apply

`home/run_after_90-apply-codex-settings.fish.tmpl` passes the chezmoi `[data]` value as `--environment external` or `--environment internal` to `uv run --script app-settings/codex/apply.py`. The uv wrapper installs uv on first use. Codex can stay open.

If the environment is missing or invalid, report the recovery steps from chezmoi. A missing key or invalid scalar in TOML normally calls for `chezmoi apply --init`. For YAML, JSON, or configuration conflicts, relay the `chezmoi edit-config` instructions. Running Apply requires authorization.

The helper locks concurrent helper runs, backs up changed files under `$CODEX_HOME/settings-sync-backups/`, and checks source and live snapshots before atomic replacement. Backups may contain secrets. Other apps can still write. Report concurrent changes and retry failed Apply. The next Apply restores managed fields after later edits.

## Verification

Parse the edited TOML. Confirm preserved local paths and unselected live fields. From the repository root, run `uv run --locked python -m unittest discover -s tests/codex_settings`.
