# Orchard Development Guide

## Overview

`orchard` is a macOS-only Fish executable on PATH. Use absolute XDG paths. Unset, empty, or relative values select these defaults:

| Directory | Default | Contents |
| --- | --- | --- |
| `$XDG_CONFIG_HOME/orchard` | `~/.config/orchard` | `apps/*.fish` |
| `$XDG_CACHE_HOME/orchard` | `~/.cache/orchard` | Archives and DMG mounts |
| `$XDG_STATE_HOME/orchard` | `~/.local/state/orchard` | Pending callbacks surviving cache cleanup |

### Commands

- `orchard list` shows each app’s installation status and installed version when available.
- `orchard validate [app_id ...]` checks selected packages or all by default.
- `orchard install [--force] <app_id>` installs or forces reinstallation.
- `orchard migrate brew [--plan]` identifies outdated casks with and without matching packages. Omit `--plan` to migrate matches.
- `orchard cleanup` removes the cache directory.

## Architecture

### Script structure

Follow the executable header for section order. Initialization sets XDG directories. [Public API](public-api.md) helpers precede loading and DMG helpers. Main dispatches to command handlers.

### App loading flow

`_orchard_load_app <app_id>` sources `$_orchard_apps_dir/$app_id.fish`, checks required fields, ID syntax and filename, archive type, and URL or resolver. It applies [bundle defaults](app-package-format.md#optional-variables-fish-set-g).

### Validate flow

Clear per-app variables and callbacks before sourcing each package. Check metadata including `orchard_app_pkg_name` usage and resolver presence without running resolvers, downloading, or installing.

### Install flow (high level)

1. Load the package. Stop on invalid metadata. Skip completed installs unless forced.
2. Resolve dynamic URLs once. Derive cache paths from URL hash and archive type. Validate cached, new, and resumed archives. Discard invalid downloads. Stop on download failure before mounting or extraction.
3. Ask running apps to quit through `osascript`. Run the optional before-install callback.
4. Mount DMGs to copy the app or install the enclosed PKG, then unmount. Extract ZIPs for bundle replacement. Run `installer -pkg ... -target /` for PKGs.
5. Run the optional after-install callback on success.

**DMG cleanup** — Use a unique mount directory and detach only that mount. On detach or directory removal failure, report the path and return nonzero. During validation, retain the archive and stop. After installation, keep the app and run setup. Cleanup failure alone never triggers Homebrew restoration.

**Bundle recovery** — Stage DMG and ZIP bundles beside the destination, back up the existing app, then promote the staged bundle. Remove the backup on success. On failure, restore it. If restoration fails, retain and report the backup path. Recovery excludes PKGs and callback side effects.

**Pending setup** — For packages with an after-install callback, record `installing` before installation and switch to `callback` only after success. Setup failure returns nonzero and retains the record. Success removes it.

- Ordinary install retries only setup when the bundle exists and the phase is `callback`. Skip URL resolution and download. Account for partial callback side effects.
- Repeat installation for incomplete or legacy empty records, even if a failed forced replacement left the old bundle.
- Failures predating state tracking require `--force` to rerun setup.

### Homebrew migration failures

Propagate `brew outdated` query errors. Prepare and validate each archive before uninstalling its cask. If installation fails, try reinstalling through Homebrew, possibly at a newer version. For setup-only failures, retry `orchard install <app_id>`.

Continue after uninstall or install failures. Return nonzero if any candidate failed, even when also reporting missing packages.

## Dependencies

- **Downloads and APIs** — `aria2c`, `curl`, `jq`.
- **Archives and metadata** — `hdiutil`, `ditto`, `installer`, `unzip`, `defaults`.
- **Replacement** — `mktemp`, `mv`, `rm`, and `sudo` for writes to `/Applications` and `/usr/local/bin`.
