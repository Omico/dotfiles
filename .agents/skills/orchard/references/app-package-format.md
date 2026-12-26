# Orchard App Package Format

## File and naming

Use lowercase IDs with optional hyphens, e.g. `codex-app`. Save `apps/<app_id>.fish` under `$XDG_CONFIG_HOME/orchard` (default `~/.config/orchard`).

## Required variables (Fish set -g)

- `orchard_app_id` matches the filename without `.fish`.
- `orchard_app_display_name` may contain spaces.
- `orchard_app_download_type` is `dmg`, `zip`, or `pkg`.
- `orchard_app_download_url` is a double-quoted direct archive URL or a 302 redirect. With a resolver, leave the initial URL empty. Otherwise a URL is required.

## Optional variables (Fish set -g)

- `orchard_app_bundle_name` defaults to `$orchard_app_display_name.app`. Override for different archive names.
- `orchard_app_bundle_path` defaults to `/Applications/$orchard_app_bundle_name`.
- Set `orchard_app_pkg_name` to the installer filename for a DMG containing a PKG instead of a copyable app.

## Optional callbacks (no arguments)

- `orchard_before_install_callback` runs after archive preparation. Return nonzero to stop installation.
- `orchard_after_install_callback` runs after successful installation. Account for retries after partial setup. See [CLI helpers](public-api.md#cli-in-path-post-install).
- `orchard_resolve_installed_version_callback` prints the version for `orchard list`. Otherwise Orchard reads `CFBundleShortVersionString` from `Info.plist`.
- `orchard_resolve_download_url_callback` runs once per archive preparation for installation or migration, before download. Set `orchard_app_download_url` and return 0. On failure, report to stderr, leave no invalid URL, and return 1.

Use Fish and CLI tools only in packages. Never embed or invoke other scripting languages. Prefer [GitHub helpers](public-api.md#fetching-urls) for release assets. Parse custom API responses with `jq` or HTML from `curl -sL` with `string match -r`.

```fish
function orchard_before_install_callback
    # e.g. kill running app before reinstall
end

function orchard_after_install_callback
    open -a "My App"
end
```

## Template

```fish
set -g orchard_app_id <app_id>
set -g orchard_app_display_name "<display name>"
set -g orchard_app_download_url "<direct URL>"
set -g orchard_app_download_type dmg
```

## Reference: Homebrew Cask

Use `brew info --cask <cask_name>` for homepage and version. When available, map artifact URL, format, display name, and bundle name to the fields above.

## Finding casks to convert to orchard

Run this Bash snippet from the repository root. Check source packages to include new definitions before `chezmoi apply`. Use `orchard migrate brew --plan` to inspect deployed packages instead.

```bash
(
  apps=home/dot_config/exact_orchard/exact_apps
  [[ -d "$apps" ]] || { echo "Missing source directory: $apps" >&2; exit 1; }
  outdated=$(brew outdated --cask -q --greedy-auto-updates) || exit $?
  while IFS= read -r cask; do
    if [[ -n "$cask" && ! -f "$apps/$cask.fish" ]]; then
      printf '%s\n' "$cask"
    fi
  done <<< "$outdated" | sort
)
```

Confirm `auto_updates true` and a supported archive URL before creating `home/dot_config/exact_orchard/exact_apps/<cask_name>.fish`.

## Notes

Never set `_orchard_*` variables. Install computes `_orchard_app_download_url_hash` and `_orchard_app_archive_cache_path` after URL resolution.
