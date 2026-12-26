# Orchard Package Public API

The executable defines these functions before sourcing packages.

## Fetching URLs

- `orchard_fetch_github_api <path>` requests `https://api.github.com/<path>`. HTTP 200 with a nonempty body prints the body and returns 0. Otherwise report to stderr and return 1.
- `orchard_fetch_github_release_asset_url <owner/repo> <regex>` prints the latest release's first matching asset's `browser_download_url` and returns 0, or 1 if missing. Single-quote the jq `test()` regex to preserve `$` and escape literal dots.

```fish
function orchard_resolve_download_url_callback
    set -l _pattern 'MyApp_.*_aarch64\.dmg$'
    test (uname -m) != arm64; and set _pattern 'MyApp_.*_x64\.dmg$'
    set -l _url (orchard_fetch_github_release_asset_url "owner/repo" "$_pattern")
    or begin
        echo "No matching release asset" >&2
        return 1
    end
    set -g orchard_app_download_url "$_url"
    return 0
end
```

## CLI in PATH (post-install)

Call these in `orchard_after_install_callback`. Both create `/usr/local/bin` if needed and expose `<cli_name>` there.

- `orchard_cli_wrapper <cli_name> [binary_name]` creates a Bash script that executes `$orchard_app_bundle_path/Contents/MacOS/<binary_name>`. The binary name defaults to the CLI name.
- `orchard_cli_symlink <cli_name> <relative_path>` links to `$orchard_app_bundle_path/<relative_path>` for nested helpers and scripts.

```fish
# Firefox: main binary is Firefox in Contents/MacOS
function orchard_after_install_callback
    orchard_cli_wrapper firefox
end

# Tailscale: binary name differs from desired command
function orchard_after_install_callback
    orchard_cli_wrapper tailscale Tailscale
end

# VS Code: CLI is in Resources
function orchard_after_install_callback
    orchard_cli_symlink code Contents/Resources/app/bin/code
end
```
