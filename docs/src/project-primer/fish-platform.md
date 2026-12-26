# Fish Platform

`home/dot_config/fish/exact_conf.d/00-fish-platform.fish.tmpl` sets `fish_platform` from `.chezmoi.os` and `.chezmoi.kernel.osrelease` at apply time. Rerun `chezmoi apply` after changing OS or environment.

- Prefer this read-only value over `uname`. Values are `darwin`, `linux`, `wsl`, `msys`, and `other`.
- Before configuration loads, guard dependent functions with `set -q fish_platform`. Fail clearly if unset.
- Under `home/dot_config/fish/`, place shared files directly in `exact_conf.d/` or `exact_functions/`. Use `exact_<fish_platform>/` subdirectories for platform files. WSL loads `exact_wsl`, not `exact_linux`.
- Targets are macOS, Linux, and WSL. Native Windows shells use separate configuration.
