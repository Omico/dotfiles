# Codex settings

## Ownership

`app-settings/codex/settings.shared.toml` manages selected `[settings]` leaves and optional top-level `remove` entries in `$CODEX_HOME/config.toml` (default `~/.codex/config.toml`).

Keep MCP, providers, credentials, project trust, and runtime state local or APM-managed. Plugin enablement does not install plugins.

## Source edits

- Change only requested leaves. Apply replaces arrays whole. Empty tables own nothing.
- Deleting an assignment preserves its live value. To delete that value, add its literal key-segment array to `remove`. Keep unrelated removals.
- Reject conflicting assignments, overlapping paths, whole-table removals, and table/scalar conflicts.
- Check `preserve` in `~/.config/codex-settings/settings.local.toml`. Exact leaf paths block both updates and removals, even for absent values. Keep this machine-specific file local.

## Apply

`home/run_after_90-apply-codex-settings.fish.tmpl` runs `uv run --script app-settings/codex/apply.py`. The wrapper installs uv on first use. Codex can stay open.

The helper locks concurrent helper runs, backs up changed files under `$CODEX_HOME/settings-sync-backups/`, and checks source and live snapshots before atomic replacement. Backups may contain secrets. Other apps can still write. Report concurrent changes and retry failed Apply. The next Apply restores managed fields after later edits.
