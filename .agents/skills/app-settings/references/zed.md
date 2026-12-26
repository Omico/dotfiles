# Zed settings

## Ownership

Require both files under `app-settings/zed/`:

- `settings.shared.json` contains portable top-level values only.
- `settings.ignored.json` lists local keys excluded from shared settings and filtered during Apply. Preserve `agent_servers`, `context_servers`, `language_models`, and `ssh_connections` exclusions.

## Apply

On macOS, Linux, and WSL, `home/run_after_90-apply-zed-settings.fish.tmpl` reads repository sources through the [shared Fish engine](vscode-based.md#fish-implementation-layout).

After validation, replace whole managed values in `~/.config/zed/settings.json`. Preserve live-only keys and write changed files atomically as canonical JSON.
