# Orchard Development Guidelines

Use English for comments and user-facing strings. Follow the repository root’s `docs/src/project-primer/orchard.md` for paths, sync, and verification.

## App package standards

- Follow the [package format](app-package-format.md), including Fish-only callbacks.
- Use descriptive underscore-prefixed snake_case locals, e.g. `set -l _website_links_base ...`.
- Choose a [CLI wrapper or symlink](public-api.md#cli-in-path-post-install) by binary location.

## Main script standards

- Match the header's structure comment to section order.
- Define package-callable functions in Public API without leading underscores. Place internal `_*` helpers after public functions in each section.
- Preserve compatibility with existing packages. Document helpers in [Public API](public-api.md), fields and callbacks in the package format, and behavior, architecture, and dependencies in the [development guide](development.md).
- Report errors with `echo "message" >&2`. Use `return 1` for recoverable failures and `exit 1` to stop.

## Completions

Keep Fish completions synchronized with [commands and options](development.md#commands).

## Converting from Homebrew Cask

Follow [cask mapping and candidate selection](app-package-format.md#reference-homebrew-cask).

## Checklists

### Before committing app package changes

Verify filename and ID, required fields, bundle or installer overrides, reserved variables, local names, and language. Check resolver success and failure against the callback contract. Use the primer’s verification scope to distinguish source checks from deployment.

### Before committing changes to the Orchard executable

Check section order, header, naming, error streams, language, and affected API, package, or behavior docs.
