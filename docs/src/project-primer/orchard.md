# Orchard

## Source Map

Edit chezmoi sources. `chezmoi apply` installs them at these paths.

| Component | Source | Installed path |
| --- | --- | --- |
| Package | `home/dot_config/exact_orchard/exact_apps/<app_id>.fish` | `~/.config/orchard/apps/<app_id>.fish` |
| Executable | `home/dot_local/bin/executable_orchard` | `~/.local/bin/orchard` |
| Completion | `home/dot_config/fish/completions/orchard.fish` | `~/.config/fish/completions/orchard.fish` |

## Routing

- Use `orchard` for packages, public API, executable, and completions.
- Also use `orchard-migrate-brew` for cask conversions and cask-based packages.

## Repository Rules

Check cask candidates against `home/dot_config/exact_orchard/exact_apps/*.fish` from the repository root.

## Verification

**Cask authoring only** — Under `orchard-migrate-brew`, finish source checks and report the pending steps below. Stop before Apply or runtime checks unless the user authorized them.

**Deployment** — For other Orchard source changes, run `chezmoi apply`. For cask authoring, run only the authorized steps. After Apply, verify the installed files:

- **Packages** — Run `orchard validate <app_id>` and `orchard list`.
- **Installation changes** — When practical, run `orchard install <app_id>` with or without `--force`.
- **Executable or completions** — When practical, test affected subcommands and Fish completions.

List checks skipped for network, sudo, or GUI requirements.
