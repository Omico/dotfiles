# Fish Development Workflow

## Formatting

Format touched files when practical. Limit batch formatting to the affected subtree.

```bash
fish_indent -w path/to/script.fish
```

```bash
find path/to/fish/files -name '*.fish' -print0 | xargs -0 fish_indent -w
```

## Syntax Checks

Check every changed script. Use either form:

```bash
fish -n path/to/script.fish
fish --no-execute path/to/script.fish
```

For a subtree:

```bash
find path/to/fish/files -name '*.fish' -print0 | xargs -0 -n1 fish --no-execute
```

## Reloading Changes

- **Snippets and functions** — Run `source /path/to/file.fish`.
- **Moved or renamed autoload files** — Start a shell or run `functions -e <name>` to reload on next use.
- **Executables** — Run directly. Start a fresh shell if lookup paths or generated files changed.

## Debugging

Use `if not <command>` or inspect `$status`. Send temporary diagnostics to stderr and remove them before finishing. Verify expected failures return nonzero with clear diagnostics.
