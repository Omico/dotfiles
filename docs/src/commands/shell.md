# Shell

Reload Fish configuration and push local config changes back into chezmoi.

## `chezmoi_add_configs`

**Platforms:** Unix (`linux`, `darwin`, `wsl`)

Add local configuration to the chezmoi source tree: format Fish with `fish_indent` without resetting directory or file permissions, then use native `chezmoi re-add` for managed files and `chezmoi add` for new files in Fish `conf.d` and `functions` (including platform scopes), Ghostty, and Starship. Preserve existing source attributes, including `exact_` directories and templates.

For Fish and Ghostty, forget managed non-template files that are missing locally in the selected directories only when chezmoi has a last-applied record and the current source content matches that record, so the next apply does not restore deleted files. Preserve and report source files that have never been applied or have pending content changes. Preserve templates, ignored files, and Fish files for other platform scopes. Checking last-applied file hashes requires `jq`.

## `fish-reload`

**Platforms:** Unix (`linux`, `darwin`, `wsl`)

Check the syntax of `config.fish` and all `conf.d/*.fish` files before sourcing them in the current shell. Stop on the first load failure. Changes from files already loaded remain in effect.

```shell
fish-reload [-v|--verbose]
```

## `fish-startup`

**Platforms:** Unix (`linux`, `darwin`, `wsl`)

Profile Fish startup, print five wall-clock samples, and print the slowest profile rows. The default sample is non-interactive. `--interactive` measures the prompt.

```shell
fish-startup [-i|--interactive]
```

The profile file stays under `/tmp`. A sandbox denial for `fnm_multishells` exits non-zero and skips the ranking.
