# Fish Platform

Read this when a Fish change depends on `fish_platform` or a platform directory.

- `fish_platform` is initialized in `home/dot_config/fish/exact_conf.d/00-fish-platform.fish.tmpl` from chezmoi data (`.chezmoi.os`, `.chezmoi.kernel.osrelease`).
- Re-run `chezmoi apply` after moving Fish config to a different OS or environment (for example WSL vs native Linux); the rendered value is fixed at apply time, not detected at shell startup.
- Expected values are `darwin`, `linux`, `wsl`, `msys`, and `other`.
- Prefer `fish_platform` over direct `uname` checks in Fish code.
- Treat `fish_platform` as read-only outside its initializer.
- Put platform files in `home/dot_config/fish/exact_conf.d/exact_<fish_platform>/` and `home/dot_config/fish/exact_functions/exact_<fish_platform>/`. Autoload reads that value, so `wsl` loads `exact_wsl`, not `exact_linux`.
- Put shared snippets and functions directly under `exact_conf.d/` and `exact_functions/`. Targets are macOS, Linux, and WSL. Native Windows shell configuration is separate.
- If a function may run before config loading, check `set -q fish_platform` and fail fast with a clear error when it is missing.
