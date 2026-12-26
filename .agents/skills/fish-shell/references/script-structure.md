# Fish Script Structure

## File Roles

- **Startup** — Keep broad setup in `config.fish` and focused snippets in `conf.d/*.fish` where supported.
- **Autoload** — Put one primary public function in `functions/<name>.fish` matching its name.
- **Completions** — Use `complete -c <command>` in `completions/<command>.fish`. Compute candidates without installs, network access, or state changes.

## Execution Scope

Guard interactive and login setup with `status is-interactive` and `status is-login` respectively. Avoid delays, noise, and side effects in non-interactive shells.

## Interpreter Boundaries

Prefer maintainable Fish. Keep other languages in dedicated files with explicit arguments and streams. Never embed programs via `python -c`, `node -e`, or similar strings. Let Fish handle platform routing, dependencies, and diagnostics.

## Shebangs

Give standalone scripts executable permissions and a first line of `#!/usr/bin/env fish`. Add a blank line for readability if useful. Follow local conventions for sourced files.

## Function Shape

Put the public function before private helpers such as `__*`. Follow local helper placement rules. Use `--description` and close with a standalone `end`. Validate, prepare, execute, then report.

## Arguments and Variables

- Read `$argv` into descriptive `set -l` locals. Reserve `set -gx` for child-process exports.
- Document sensible defaults in descriptions, usage, or comments.
- Immediately above public functions using global configuration, document each variable, how to set it, and its effect.

## Command Lists

Execute complex commands as lists to preserve arguments. Join only for diagnostics.

```fish
set -l cmd command-name --flag
set -a cmd --option $value

printf "Running %s\n" (string join -- " " $cmd) >&2
$cmd
```

## Errors and Wrappers

Validate early, check dependencies with `command -q`, and return nonzero on failure. Use `return 1` for invalid input.

Reuse existing helpers before extracting shared logic. For missing binaries in this repository, follow `docs/src/project-primer/fish-wrappers.md` from the repository root. Keep wrappers thin and forward `$argv`. Call helpers directly unless a wrapper adds validation, normalization, state changes, diagnostics, or a distinct responsibility.

## Template

```fish
function example-command --description 'Short, action-oriented description'
  set -l target $argv[1]

  if test -z "$target"
    printf "Usage: example-command <target>\n" >&2
    return 1
  end

  if not test -e "$target"
    printf "Target '%s' does not exist.\n" "$target" >&2
    return 1
  end

  printf "Processing %s...\n" "$target"
end
```
