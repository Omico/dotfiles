# Commands Docs

## Contract

Update docs alongside public Fish autoload commands.

## Files to update

- **`docs/src/commands/<topic>.md`** — Give each command a level-two heading with its name in backticks, platforms, a short description, and any non-obvious usage or flags.
- **`docs/src/commands/index.md`** — Maintain alphabetical topic rows under **Browse by topic**.
- **`docs/.vitepress/commands.sidebar.mts`** — Manually add links only for new topics. Sort alphabetically after Overview.

## Platforms

Set **Platforms** per command or once at the top for a uniform page.

| Source path | **Platforms** value |
| --- | --- |
| `home/dot_config/fish/exact_functions/<name>.fish` | Unix (`linux`, `darwin`, `wsl`) |
| `home/dot_config/fish/exact_functions/exact_darwin/<name>.fish` | macOS (`darwin`) |
| `home/dot_config/fish/exact_functions/exact_linux/<name>.fish` | Linux (`linux`) |
| `home/dot_config/fish/exact_functions/exact_wsl/<name>.fish` | WSL (`wsl`) |

## Topic choice

Prefer an [existing topic](../commands/index.md).

## Exclusions

- Document private helper changes only when user-visible behavior changes.
- Document completion-only changes only when usage or flags change.

## Verification

```bash
fish --no-execute home/dot_config/fish/relative/path/to/script.fish
pnpm --filter ./docs docs:lint
```

Run `pnpm --filter ./docs docs:build` when changing sidebar config or many command pages.
