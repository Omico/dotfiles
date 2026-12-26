# Fish

Use `fish-shell` for portable idioms, formatting, and script design.

## Scope

These rules cover Fish configuration, executables, and repository scripts. For Orchard changes, read [Orchard](orchard.md), then load `orchard`.

## Contract

- Edit chezmoi sources. Follow [English only](english-only.md).
- Start Fish files under `home/dot_config/fish/` (including sourced snippets) and standalone Fish executables under `home/dot_local/bin/` with `#!/usr/bin/env fish`.
- Use autoload for platform-only commands. Reserve standalone executables for commands installed outside Fish autoload.

## Optional tool initialization

Check fnm and mise with `command -q` and invoke each by name on the same line. Avoid `type -q`, extra `command` prefixes, and temporary path variables. Missing tools must remain optional during `fish-reload`.

```fish
command -q fnm; and fnm env --use-on-cd --shell fish | source
command -q mise; and mise activate fish | source
```

## Layout

Under `home/dot_config/fish/`, keep `exact_` prefixes for declarative cleanup. Applied paths omit them.

- **Startup** — `exact_conf.d/*.fish`
- **Functions** — `exact_functions/<command>.fish`
- **Completions** — `completions/<command>.fish`

For platform-specific snippets and functions, insert `exact_<platform>/` before the filename. Read [Fish platform](fish-platform.md) for platform directories or `fish_platform`.

Standalone executables use `home/dot_local/bin/executable_<name>`. Repository scripts use `scripts/*.fish`.

## Function layout

- Keep one primary public function per autoload file. Only platform subdirectories are allowed.
- Prefix private helpers with `__`. Put shared helpers in `exact_conf.d/` if needed before autoload, otherwise in the public command file.
- Before extracting a helper, check for reuse, shared setup, or a distinct responsibility. Otherwise inline short single-use calls.
- For installer wrappers, read [Fish wrappers](fish-wrappers.md).

## Commands docs

Update [Commands docs](commands-docs.md) alongside public autoload changes.

## Startup measurement

Use `fish-startup` for non-interactive startup and `fish-startup --interactive` for prompt initialization. Count `home/run_*` scripts toward `chezmoi apply` unless they appear in the startup profile.

## Workflow

Before adding, renaming, or reordering lifecycle scripts, read [Chezmoi scripts](../chezmoi-scripts.md).

From the repository root with Fish and chezmoi on PATH, run:

```bash
uv run --locked pytest -q tests/chezmoi/test_fish.py
```

Tests check standalone syntax and public function names against command headings. They render templates for Apple Silicon macOS, Ubuntu 24.04 (amd64 and arm64), and WSL (amd64). Each template must produce at least one script. Tests parse nonempty outputs without executing them.

For a single non-template file, use `fish --no-execute home/dot_config/fish/relative/path/to/script.fish`.

Run `chezmoi apply` to propagate changes to `$HOME` when needed. After applying executables, open a new shell or invoke them by full path.
