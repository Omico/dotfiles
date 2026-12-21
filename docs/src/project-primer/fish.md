# Fish

Read this before editing Fish files in this repository. This reference owns local paths, repository contracts, and the syntax check below. Use the Fish shell style skill (`fish-shell`) for portable idioms, formatting, and script design.

## Scope

- Fish config, snippets, functions, or completions under `home/dot_config/fish/`
- Fish-based executables under `home/dot_local/bin/executable_*`
- Fish helper scripts that are maintained in this source tree

If the change touches Orchard files, read [orchard](orchard.md) for chezmoi source paths, then load the Orchard app manager skill (`orchard`) for package format and API rules.

## Contract

- Edit the chezmoi source paths, not the applied files in `$HOME`.
- Follow [english-only](english-only.md) for comments, descriptions, messages, and user-facing output.
- Put a platform-only command in `home/dot_config/fish/exact_functions/exact_<platform>/<command>.fish`. Use `home/dot_local/bin/executable_*` only for a command installed outside Fish autoload.
- Start Fish files under `home/dot_config/fish/` with `#!/usr/bin/env fish`.
- Start standalone Fish executables under `home/dot_local/bin/` with `#!/usr/bin/env fish`.
- Keep the shebang in `conf.d` snippets even though Fish sources those files.
- Follow existing names: `executable_<name>` for local executables and `<command>.fish` for completions.

## Optional tool initialization

In Fish startup snippets, use `command -q` to check for fnm and mise on PATH, then invoke each tool by name on the same line. Avoid `type -q`, a second `command` prefix, and temporary variables for executable paths.

```fish
command -q fnm; and fnm env --use-on-cd --shell fish | source
command -q mise; and mise activate fish | source
```

Keep missing tools optional when `fish-reload` sources these snippets.

## Layout

- **Startup snippets**: `home/dot_config/fish/exact_conf.d/*.fish`
- **Platform startup snippets**: `home/dot_config/fish/exact_conf.d/exact_<platform>/*.fish`
- **Functions**: `home/dot_config/fish/exact_functions/<command>.fish`
- **Platform functions**: `home/dot_config/fish/exact_functions/exact_<platform>/<command>.fish`
- **Completions**: `home/dot_config/fish/completions/<command>.fish`
- **Executables**: `home/dot_local/bin/executable_*`
- **Repository scripts**: `scripts/*.fish`

Source directories use `exact_` attributes; applied Fish paths omit those attributes. Keep them when adding files so directory cleanup remains declarative.

## Function layout

- Keep autoloaded public commands as flat `home/dot_config/fish/exact_functions/<command>.fish` files.
- Do not create feature or tool subdirectories under `exact_functions/`, such as `exact_functions/apm/`.
- The only subdirectories are `exact_<fish_platform>/`, such as `exact_darwin/` and `exact_linux/`.
- Put shared private helpers in `home/dot_config/fish/exact_conf.d/` when they must load before autoload, or in the public command file when autoload order is enough.
- Prefix private helpers with `__` and keep one primary public function per autoload file.
- Before extracting a private helper, check whether it will have more than one caller. If it would be referenced only once, evaluate whether the split is necessary; prefer inlining when it only wraps a short call chain without reuse, shared setup, or a distinct responsibility boundary.
- When the change depends on `fish_platform` or a platform directory, read [fish-platform](fish-platform.md).
- When adding an installer wrapper, read [fish-wrappers](fish-wrappers.md).

## Commands docs

When changing autoloaded public commands, read [commands-docs](commands-docs.md) and update the VitePress Commands site in the same change.

## Startup measurement

Rank Fish startup with `fish-startup`, or `fish-startup --interactive` for the prompt. Leave `home/run_*` scripts out of that ranking. Their cost belongs to `chezmoi apply`, as described in `docs/src/chezmoi-scripts.md`. Include a `run_*` script only when the profile shows it.

## Workflow

- For chezmoi lifecycle scripts under `home/run_*`, read `docs/src/chezmoi-scripts.md` from the repository root before adding, renaming, or changing execution order.
- Run the local Fish checks from the repository root with Fish and chezmoi on PATH:

  ```bash
  uv run --locked pytest -q tests/chezmoi/test_fish.py
  ```

  The tests check standalone Fish syntax and render templates for Apple Silicon macOS, Ubuntu 24.04 (amd64 and arm64), and WSL (amd64). They parse each nonempty result without executing it and require each template to produce a script on at least one target. They also compare public function names with command headings in `docs/src/commands/`.
- For a quick syntax check on a single non-template file, run:

  ```bash
  fish --no-execute home/dot_config/fish/relative/path/to/script.fish
  ```

- Run `chezmoi apply` when changes must propagate into `$HOME`.
- After applying `home/dot_local/bin/` executables, open a new shell or re-run the executable by full path.
