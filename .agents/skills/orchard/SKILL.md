---
name: orchard
description: "Use for Orchard package authoring, public API, executable behavior, or completion changes."
---

# Orchard

Orchard installs macOS apps from DMG, ZIP, or PKG archives without Homebrew. Before editing, read `docs/src/project-primer/orchard.md` from the repository root for source paths, sync, and verification.

## Select the references

Read only the references needed for the task.

- **All edits** — [Development guidelines](references/development-guidelines.md).
- **Fields, callbacks, templates, and cask mapping** — [Package format](references/app-package-format.md). Only consider casks with `auto_updates true` during candidate discovery.
- **GitHub and CLI helpers** — [Public API](references/public-api.md) covers `orchard_fetch_*`, `orchard_cli_wrapper`, and `orchard_cli_symlink`.
- **URLs, redirects, bundles, DMG installers, and custom APIs** — [Package examples](references/package-examples.md).
- **Executable and completions** — [Development](references/development.md) covers architecture, commands, installation, validation, recovery, and dependencies.

## Checklist before finishing

Follow the primer's sync and verification steps. Complete the applicable [package checklist](references/development-guidelines.md#before-committing-app-package-changes) or [executable and public API checklist](references/development-guidelines.md#before-committing-changes-to-the-orchard-executable).
