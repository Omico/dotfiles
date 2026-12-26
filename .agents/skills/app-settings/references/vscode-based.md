# Code and Cursor settings

## Source paths

In `app-settings/vscode-based/`, require `shared.json`. Optional `code.json` and `cursor.json` default to `{}`. Ignore files contain arrays of top-level key strings and default to `[]`.

## Layer rules

- Put identical values in `shared.json`. Track app-only values and overrides in `code.json` or `cursor.json`.
- For differing `yaml.disableSchemaDetection` lists, share the longer list and put the shorter list in its app layer.
- Prefer brace globs such as `**/{.github,.gitea,.forgejo}/workflows/*.{yml,yaml}`.

## Source edits

For single-app edits, preserve the other app’s effective value. When removing a shared key, retain the other app’s override or move its inherited value into its layer.

- **Global ignore** — Add the key to `ignored.json` and remove it from all managed layers.
- **App ignore** — Add it to `<app>.ignored.json` and remove it from shared and that app's layer.

## Apply pipeline

`home/run_after_90-apply-vscode-settings.fish.tmpl` reads both apps’ settings from `.chezmoi.sourceDir/../app-settings/vscode-based/` and propagates failures. Apply requires authorization for both.

| Platform | Code | Cursor |
| --- | --- | --- |
| darwin | `~/Library/Application Support/Code/User/settings.json` | `~/Library/Application Support/Cursor/User/settings.json` |
| linux / wsl | `~/.config/Code/User/settings.json` | `~/.config/Cursor/User/settings.json` |

For each app, override shared keys with app values, exclude both ignore lists, then replace entire managed top-level values in live settings. Preserve all other keys. Prepare both outputs before replacing either. Parse or merge errors leave both unchanged.

## Fish implementation layout

`app-settings/apply.fish` handles JSONC parsing and transactional writes for both editors and Zed. Python integration tests use isolated live files.

- Require Fish, `iconv`, and `jq` 1.7+ with literal-number preservation checked at startup.
- Reject symlinks and non-regular inputs. Require strict JSON sources. Missing live files start as `{}`. Existing empty or comment-only files fail.
- Validate UTF-8 and reject raw NUL before Fish capture. Strip live JSONC comments and trailing commas outside strings. Reject invalid or out-of-range numbers. Use `jq` for single-document validation and shallow merges.
