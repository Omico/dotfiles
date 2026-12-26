---
name: orchard-migrate-brew
description: "Use for Homebrew-to-Orchard migration or cask package authoring, including GitHub cask lookup when local brew is unavailable."
---

# Orchard: migrate from Homebrew

Use `orchard` and its `references/app-package-format.md` for cask mapping and package checks. Use `orchard` alone for ordinary package edits and `fish-shell` for unrelated shell work.

## Boundaries

- Run plans and migrations in the user's real environment when Homebrew state matters.
- Require explicit confirmation for migration or any `brew` command that changes or removes casks. A plan authorizes no changes.
- Write comments and user-visible strings in English. Summarize results unless full logs are requested.

## Select the workflow

Explicit cask names (even one) or package requests select targeted handling. Otherwise start with a global dry run.

## Global migration

- Run `orchard migrate brew --plan`. Group outdated casks by Orchard package availability.
- If none can migrate, report that and stop without asking.
- Otherwise ask to uninstall eligible Homebrew casks and reinstall through Orchard.
- Run `orchard migrate brew` only if confirmation covers all current candidates. The command cannot select a subset. Report successes and failures.
- If declined, leave casks unchanged and offer to author missing packages.

## Targeted casks and package authoring

Check `home/dot_config/exact_orchard/exact_apps/<cask>.fish` from the repository root for each requested cask.

- **Present** — Explain migration or suggest `orchard install <app_id>` if migration is unnecessary.
- **Missing** — Use `brew info --cask <cask>` or, without brew, fetch the cask from `Homebrew/homebrew-cask` via GitHub API. Extract homepage, download URL, and install details. Ask about missing details, including special installation steps.
- A package request authorizes writing the corresponding source file using `orchard` without further confirmation.

## Completion

Keep plans and migrations within scope. A package request alone authorizes no deployment. Complete the `orchard` source checks and report pending steps from the Verification section of `docs/src/project-primer/orchard.md` at the repository root.
