# Fish

Read this before editing Fish files in this repository. This reference owns local paths, repository contracts, and the syntax check below. Use the Fish shell style skill (`fish-shell`) for portable idioms, formatting, and script design. Open the smallest matching reference, then another when the edit crosses that surface, such as structure and idioms, or design and formatting.

## Scope

- Fish config, snippets, functions, or completions under `home/dot_config/fish/`
- Fish-based executables under `home/dot_local/bin/executable_*`
- Fish helper scripts that are maintained in this source tree

If the change touches Orchard files, read [orchard](orchard.md) for chezmoi source paths, then load the Orchard app manager skill (`orchard`) for package format and API rules.

## Contract

- Edit the chezmoi source paths, not the applied files in `$HOME`.
- Follow [english-only](english-only.md) for comments, descriptions, messages, and user-facing output.
- When creating any new script or command, choose the target path by platform scope first: platform-exclusive scripts must be Fish functions under `home/dot_config/fish/exact_functions/exact_<platform>/<command>.fish`, not `home/dot_local/bin/executable_*`; use `home/dot_local/bin/executable_*` only for commands that should be installed as standalone executables outside the Fish platform autoload tree.
- Start Fish files under `home/dot_config/fish/` with `#!/usr/bin/env fish`.
- Start standalone Fish executables under `home/dot_local/bin/` with `#!/usr/bin/env fish`.
- Keep the shebang in `conf.d` snippets even though Fish sources those files.
- Follow existing names: `executable_<name>` for local executables and `<command>.fish` for completions.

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

- Keep autoloaded public commands as flat `functions/<command>.fish` files.
- Do not create feature- or tool-specific subdirectories under `functions/`, such as `functions/apm/`.
- The only allowed subdirectories under `functions/` are platform routers: `darwin/`, `linux/`, and future platform names.
- Put shared private helpers for a feature in `conf.d/` startup snippets when they must load before autoload, or colocate them with the public command file when autoload order is sufficient.
- Prefix private helpers with `__` and keep one primary public function per autoload file.
- Before extracting a private helper, check whether it will have more than one caller. If it would be referenced only once, evaluate whether the split is necessary; prefer inlining when it only wraps a short call chain without reuse, shared setup, or a distinct responsibility boundary.

## Platform routing

- `fish_platform` is initialized in `home/dot_config/fish/exact_conf.d/00-fish-platform.fish.tmpl` from chezmoi data (`.chezmoi.os`, `.chezmoi.kernel.osrelease`).
- Re-run `chezmoi apply` after moving Fish config to a different OS or environment (for example WSL vs native Linux); the rendered value is fixed at apply time, not detected at shell startup.
- Expected values are `darwin`, `linux`, `wsl`, `msys`, and `other`.
- Prefer `fish_platform` over direct `uname` checks in Fish code.
- Treat `fish_platform` as read-only outside its initializer.
- Put platform-specific startup or function files under `conf.d/<platform>/` or `functions/<platform>/`, following the script placement rule in Contract.
- Put shared Fish startup snippets and functions directly under `conf.d/` and `functions/`. Fish configuration targets macOS, Linux, and WSL; native Windows shell configuration is separate.
- If a function may run before config loading, check `set -q fish_platform` and fail fast with a clear error when it is missing.

## Installer wrappers

For wrappers that install an upstream CLI when its binary is missing, reuse `__ensure_binary_and_forward` from `home/dot_config/fish/exact_conf.d/00-core-functions.fish`. Keep public wrappers thin and do not duplicate that helper under `functions/`.

```fish
__ensure_binary_and_forward --bin <path> --name <short_name> --install <function> -- $argv
```

- Pass `--install` with a function that installs the binary; the function receives the binary path.
- Put first-time session setup in that function when the current shell must be activated after install.
- Put `--` before `$argv` so user flags are forwarded to the installed command.
- Follow `home/dot_config/fish/exact_functions/rustup.fish` and `home/dot_config/fish/exact_functions/bun.fish` as examples, and `home/dot_config/fish/exact_functions/mise.fish` when install also activates the current session.

## Commands docs

When changing autoloaded public commands, read [commands-docs](commands-docs.md) and update the VitePress Commands site in the same change.

## Startup measurement

Rank Fish startup with `fish-startup`, or `fish-startup --interactive` for the prompt. Leave `home/run_*` scripts out of that ranking. Their cost belongs to `chezmoi apply`, as described in `docs/src/chezmoi-scripts.md`. Include a `run_*` script only when the profile shows it.

## Workflow

- For chezmoi lifecycle scripts under `home/run_*`, read `docs/src/chezmoi-scripts.md` from the repository root before adding, renaming, or changing execution order.
- Run targeted syntax checks for touched Fish files, for example:

  ```bash
  fish --no-execute home/dot_config/fish/relative/path/to/script.fish
  ```

- Run `chezmoi apply` when changes must propagate into `$HOME`.
- After applying `home/dot_local/bin/` executables, open a new shell or re-run the executable by full path.
