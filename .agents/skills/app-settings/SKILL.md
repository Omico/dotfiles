---
name: app-settings
description: Edit managed Codex, Code/Cursor, and Zed preferences in app-settings, or maintain their automatic chezmoi Apply scripts.
---

# Application settings

Resolve `app-settings/`, `home/`, and `docs/` from the repository root. Edit `app-settings/` directly. Never import live preferences. See `docs/src/app-settings.md` for source and target paths.

## Operation and scope

- Stop after source edits unless the user requests Apply. Read-only checks authorize no live writes.
- Use the matching platform-specific `home/run_after_90-apply-*-settings.fish.tmpl` script. Code and Cursor share one script and require authorization for both to Apply.
- Follow `docs/src/project-primer/fish.md` for lifecycle edits.

## Routes

Read the matching reference before editing or applying settings.

- [Code/Cursor](references/vscode-based.md) — ownership and merge behavior.
- [Codex](references/codex.md) — TOML fields, internal overlay, and machine overrides.
- [Zed](references/zed.md) — portable settings and ignored integrations.

For new apps, identify the live target, source owner, exclusions, and lifecycle script first.

## Boundaries

Keep credentials, machine integrations, runtime state, and machine-specific overrides local. Track only selected preferences, including managed per-app overrides. Keybindings, snippets, extensions, installation, and project configuration require separate scope.

## Completion

Parse edited files in their native format. Verify ignored and preserved settings. Run applicable checks from the repository root with validation writes confined to a temporary HOME.

- **Fish merges** — `uv run --locked python -m unittest discover -s tests/vscode_settings` and `uv run --locked python -m unittest discover -s tests/zed_settings`.
- **Codex merges** — `uv run --locked python -m unittest discover -s tests/codex_settings`.
- **Lifecycle** — `uv run --locked python -m unittest discover -s tests/chezmoi -p test_app_settings.py`.
