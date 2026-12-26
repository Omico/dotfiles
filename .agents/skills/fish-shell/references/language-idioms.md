# Fish Language Idioms

## Streams

Reserve stdout for data. Send concise diagnostics, warnings, and usage to stderr. Use `echo` for fixed lines and `printf` with explicit newlines for formatted values or POSIX-shared snippets.

```fish
echo "tool: command not found" >&2
printf "tool: failed to process %s\n" $target >&2
printf "Usage: %s <target>\n" (status function) >&2
```

## Data

Preserve Fish lists. Use descriptive names like `app_version` to avoid special variables such as `version`.

Prefer `string match -r`, `split`, `replace`, `trim`, and `join` under `string`. Keep external tools for complex formats they parse more clearly or for POSIX compatibility.

```fish
set -l fish_files (string match -r '.*\.fish$' -- $files)
set -l path_parts (string split ':' -- $PATH)

if string match -q -r '^v[0-9]' -- $app_version
  ...
end
```

## Status

Chain with `; and` on success or `; or` on failure. Avoid `&&` and `||`.

```fish
build_project; or return 1
command -q tool; or begin
  echo "tool: command not found" >&2
  return 1
end

test -d "$path"; or continue
```
