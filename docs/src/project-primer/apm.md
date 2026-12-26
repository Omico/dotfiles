# APM

For `exact_conf.d/99-apm.fish` and `exact_functions/{apm-add-skill,apm-update}.fish` under `home/dot_config/fish/`, also read [Fish](fish.md).

## Source Files

Under `home/dot_apm/`, merge these sources into `~/.apm/apm.yml`:

- **Tracked** — Shared `apm.base.yml` plus `apm.external.yml` (company) or `apm.internal.yml` (home, private Omico Skills, separately installed Vita).
- **Local** — Preserve ignored `apm.custom.yml` across environments.

Use the saved `external` or `internal` selection in ignored `apm.environment` first. On first use, query the github.com account with `gh`. Select internal for `Omico`, external otherwise. If unavailable or unsuccessful, prompt manually or fail without terminal input. Save successful selections. Never query or prompt at shell startup.

- After source edits, run `__apm-merge-source-config` through `apm-update` or `apm-add-skill`.
- `apm-add-skill <package>` updates local custom dependencies. Add `--global` before the package for tracked base dependencies. Both finish with `chezmoi add` on the corresponding `~/.apm/apm.custom.yml` or `~/.apm/apm.base.yml`.
- Keep installer-generated `~/.config/fish/conf.d/apm.fish` in `home/.chezmoiignore.tmpl` to prevent cleanup.

## Migration

Before switching environments, check custom dependencies, APM's removal plan, and Vita availability. Merging configuration leaves installed packages and separate plugins untouched.

## Dependencies

Use `owner/repo/path` for GitHub. Sort `dependencies: apm:` by exact full strings. Preserve YAML structure and quoting.
