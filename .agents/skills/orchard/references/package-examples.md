# Orchard Package Examples

## Direct DMG

```fish
set -g orchard_app_id anythingllm
set -g orchard_app_display_name "AnythingLLM"
set -g orchard_app_download_url "https://cdn.anythingllm.com/latest/AnythingLLMDesktop-Silicon.dmg"
set -g orchard_app_download_type dmg
```

## Redirect

```fish
set -g orchard_app_id slack
set -g orchard_app_display_name Slack
set -g orchard_app_download_url "https://slack.com/api/desktop.latestRelease?arch=universal&variant=dmg&redirect=true"
set -g orchard_app_download_type dmg
```

## Bundle override

```fish
set -g orchard_app_id myapp
set -g orchard_app_display_name "My App"
set -g orchard_app_bundle_name "MyApp Desktop.app"
set -g orchard_app_download_url "https://example.com/MyApp.dmg"
set -g orchard_app_download_type dmg
```

## PKG inside DMG

```fish
set -g orchard_app_id example-suite
set -g orchard_app_display_name "Example Suite"
set -g orchard_app_bundle_name "Example.app"
set -g orchard_app_pkg_name "Example Installer.pkg"
set -g orchard_app_download_url "https://example.com/ExampleSuite.dmg"
set -g orchard_app_download_type dmg
```

## Custom API returning a ZIP URL

```fish
set -g orchard_app_id antigravity
set -g orchard_app_display_name Antigravity
set -g orchard_app_download_type zip
set -g orchard_app_download_url ""

function orchard_resolve_download_url_callback
    set -l _json (curl -fsSL "https://example.com/api/latest")
    or return 1
    set -l _url (printf '%s\n' $_json | jq -er '.url | strings | select(test("^https://[^[:space:]]+$"))')
    if test $status -eq 0; and test (count $_url) -eq 1
        set -g orchard_app_download_url "$_url"
        return 0
    end
    echo "Cannot resolve the download URL" >&2
    return 1
end
```
