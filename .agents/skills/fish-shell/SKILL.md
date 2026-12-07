---
name: fish-shell
description: "Use when writing, reviewing, or maintaining Fish scripts, functions, completions, or shell tooling, or when Fish startup or the prompt is slow; covers idioms, structure, formatting, and verification."
---

# Fish Shell

Base layer for Fish shell development. Load only the smallest reference that owns the current decision.

## Route

- **Language idioms**: read [language-idioms.md](references/language-idioms.md) for output streams, text/list handling, command substitutions, status checks, or success/failure chaining.
- **Script structure**: read [script-structure.md](references/script-structure.md) for file roles, shebangs, startup scope, completions, function shape, arguments, variables, wrappers, or failure paths.
- **Development workflow**: read [development-workflow.md](references/development-workflow.md) for formatting, syntax-checking, reloading, debugging, or completion checks.
- **Startup cost**: read [startup-profiling.md](references/startup-profiling.md) for slow startup, prompt lag, `fish -c`, or a `conf.d` command that runs on every shell.

Add future references by decision surface. Keep detailed guidance in references, not here.
