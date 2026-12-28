# APM

**Platforms:** Unix (`linux`, `darwin`, `wsl`)

Install and update agent skills with [APM](https://aka.ms/apm-unix).

## Choose an environment

APM and Codex share `data.environment`. During initialization, if no explicit choice or valid saved value exists, chezmoi checks the active GitHub CLI account on github.com. `Omico` and `omico-nova-bot` select `internal`. Other accounts select `external`.

To switch, run `chezmoi edit-config`. Move any existing table or array at `data.environment` to another key first. Set `data.environment` to `external` or `internal`, then run `chezmoi apply`.

To repair a missing key or invalid scalar in TOML, remove any `DOTFILES_ENVIRONMENT` entry from `[env]`, then run `chezmoi apply --init` or `chezmoi update --init`. For YAML and JSON, use the manual steps above.

Chezmoi renders the Fish configuration with `apm.external.yml` for public skills or `apm.internal.yml` for private Omico skills. Both environments use `apm.base.yml` and keep local additions in `apm.custom.yml`.

Changing the setting does not rebuild `~/.apm/apm.yml`. Open a new Fish session. With APM installed, rebuild the file and preview the update without changing installed skills.

```fish
__apm-merge-source-config; and __apm-run-global-apm update --dry-run
```

Review proposed removals before running `apm-update`. It accepts the update plan automatically.

## `apm`

Run an APM command. The wrapper installs the CLI on first use if needed.

```shell
apm --help
```

## `apm-add-skill`

Add and install one or more skills:

```shell
apm-add-skill <package> [<package> ...]
apm-add-skill --global <package> [<package> ...]
```

- **Default:** save to the local `apm.custom.yml`.
- **`--global`:** save to the tracked `apm.base.yml`, shared by both environments.
- **Package:** use `owner/repo/path/to/skill` or a GitHub file URL.

A GitHub URL ending in a repository-root `SKILL.md` selects `owner/repo`; a nested `SKILL.md` selects its containing directory.

For tracked additions specific to one environment, edit `home/dot_apm/apm.external.yml` or `home/dot_apm/apm.internal.yml` in the chezmoi source directory.

If adding, merging, installing, or linking fails, the command restores the previous source and runtime configuration, including dependencies that were already present. This does not undo package installation or link changes already made by APM. If configuration restoration fails, the command reports the retained snapshot directory for manual recovery.

## `apm-update`

Update the APM CLI and all skills configured for the selected environment, including local additions:

```shell
apm-update
```

Skill discovery preserves links owned by other installers. A legacy root directory link is migrated only when it points to APM's own skills directory; another root link is left intact and reported as a conflict.
