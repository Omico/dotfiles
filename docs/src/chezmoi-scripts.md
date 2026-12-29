# Chezmoi script naming and priority

## Naming

Use `run_after_<NN>-<group>-<purpose>.fish[.tmpl]` for recurring after scripts. The priority comes first to preserve execution order across groups.

| Group | `chezmoi apply` | `chezmoi update` | Example |
| --- | --- | --- | --- |
| `apply` | Yes | Yes | `run_after_10-apply-darwin-environment.fish.tmpl` |
| `update` | No | Yes | `run_after_90-update-pnpm.fish` |
| `gui` | Yes | No | `run_onchange_after_30-gui-darwin-terminal.fish.tmpl` |

`home/.chezmoiignore.tmpl` excludes update targets unless the command is `update`, and GUI targets during `update`. Use the group name instead of adding a command check to each script. Scripts are skipped with `update --apply=false` or `--exclude=scripts`.

For other scripts, use `run_[once_|onchange_]<before|after>_<NN>-<purpose>.fish[.tmpl]`. Brackets mark optional parts. Use two-digit priorities and lowercase kebab-case purposes. Include platform or release qualifiers only when needed, and enforce them in template conditions. Fish scripts start with `#!/usr/bin/env fish`; add `.tmpl` when rendering is required.

## Priority

Choose the phase first: `before` precedes file application; `after` follows it. Within the same directory and phase, lower numbers run first; equal numbers sort by the rest of the target name. Keep dependent scripts in the same directory. See [chezmoi application order](https://www.chezmoi.io/reference/application-order/).

These bands are repository conventions:

| Range | Responsibility |
| --- | --- |
| `00–09` | Cleanup and preparation |
| `10–19` | Environment and session activation |
| `20–29` | Shared system dependencies and policies |
| `30–39` | Application and service configuration |
| `40–79` | Reserved; define a responsibility before use |
| `80–89` | Setup verification |
| `90–99` | Maintenance and updates, including their result checks |

Start at the band's lowest number. Splitting a script preserves its priority: independent tasks share that number and sort by name. Change numbers only for explicit ordering dependencies, placing prerequisites before consumers. Preserve unrelated assignments. If dependencies conflict with bands, split responsibilities or document the exception beside the script.

## Execution

- **Frequency:** Recurring scripts run on each matching application; `once` runs content without a successful record; `onchange` runs new or changed rendered content. Renaming alone does not rerun successful `once` content, nor does reverting to previously successful content. See [chezmoi script behavior](https://www.chezmoi.io/user-guide/use-scripts-to-perform-actions/).
- **Recovery:** Scripts must tolerate retries and repeated execution. Consumers check required state even when prerequisite scripts are skipped.
- **Default shell:** The setup script reads the account's login shell with `dscl` on macOS or `getent` on Linux. It registers Fish in `/etc/shells` when missing and calls `chsh` only when the account uses another shell. Account lookup and shell registry failures stop setup so chezmoi can retry.
- **Updates:** Homebrew, Node.js, Pi, pnpm, Python, Rust, APT, Snap, and 7-Zip Zstandard updates return a nonzero status when an update step fails, so `chezmoi update` reports the failure. Node.js, Pi, pnpm, and Snap updates are skipped when their tools are absent.
- **sccache:** On macOS, `run_after_91-apply-sccache.fish.tmpl` runs after Rust maintenance at priority 90 so it can bootstrap the per-user LaunchAgent when a graphical session is available. A loaded job stays in place only when its program arguments, stderr path, and environment match the applied plist. A mismatch boots that job out and bootstraps it again. A missing graphical session waits for the next login. Bootout and bootstrap failures return their status.
- **Templates:** Empty or whitespace-only output skips execution. Templates are evaluated before scripts run; check state created during the same apply at runtime. Include inputs that should trigger `onchange` in rendered content.

## Package installation

`home/.chezmoidata/darwin.toml` owns the macOS bootstrap formulae and initial Orchard app selection. `home/.chezmoidata/ubuntu.toml` owns the Ubuntu Noble APT list. Their `run_onchange_` scripts render these lists into commands, so changing the relevant list reruns its installer, including when reverting to a previously used list. Removing a list entry does not uninstall the package. Empty lists skip installation. The complete Homebrew environment remains in `Brewfile`; routine update scripts retain their existing behavior.

The macOS bootstrap installs fnm. Node.js LTS installation and upgrades run during `chezmoi update`. Ubuntu Noble configures third-party APT sources before the package batch. Separate `run_once_after_30-ubuntu-noble-*.fish.tmpl` scripts install applications distributed outside APT, skip existing executables, and propagate failures.

`run_onchange_after_30-python.fish.tmpl` installs uv-managed Python 3.11 and 3.13 on macOS and Linux, sets 3.13 as the default interpreter, and installs The Fuck through `uv tool install`. On macOS, it also installs YubiKey Manager with uv-managed Python 3.13. Each failed step stops the script; successful steps can be retried. Project test dependencies remain in `pyproject.toml` and `uv.lock`.

During `chezmoi update`, `run_after_90-update-pi.fish` runs `pi update --all` through the Fish wrapper only when `pi` is on `PATH`.

During `chezmoi update`, `run_after_90-update-pnpm.fish` skips pnpm if no executable is on `PATH`. Otherwise it runs `pnpm self-update` from `/` to preserve project version declarations. A failure stops the update.

`run_after_90-update-python.fish.tmpl` runs during `chezmoi update` on macOS and Linux. It updates the standalone uv binary first so its Python download metadata is current, upgrades all uv-managed Python versions to their latest available patch releases, then upgrades all uv-managed tools while retaining their interpreter and version requirements. A failed step stops the script and returns its status.

`run_after_90-update-7zip-zstd.fish.tmpl` runs during `chezmoi update` on macOS and Linux. It builds the latest [7-Zip Zstandard](https://github.com/mcmilk/7-Zip-zstd) tag in `$HOME/Git/mcmilk/7-Zip-zstd`. If the checkout is missing, Git clones directly into that directory regardless of the `gcl` configuration. On Ubuntu 24.04, `build-essential` provides Make and the C++ compiler. The Alone2 program is installed as `7z` in `$HOME/.local/bin`. On macOS this script replaces Homebrew `sevenzip`. The tag is recorded at `.cache/7zip-zstd/tag` in the chezmoi working tree. A matching tag skips the build only if `$HOME/.local/bin/7z i` succeeds. A changed tag or a missing or broken executable triggers a rebuild. A failed fetch, build, or install returns that status so the next update retries.

## Application settings

`run_after_90-apply-codex-settings.fish.tmpl`, `run_after_90-apply-vscode-settings.fish.tmpl`, and `run_after_90-apply-zed-settings.fish.tmpl` apply [managed application preferences](./app-settings) on macOS and Linux, including WSL. Each resolves its source files from the repository and propagates failures. Code and Cursor remain one transactional pair. The scripts run on every apply; live settings are not imported back into the repository.

## macOS configuration

The former root `macos` script is now part of `chezmoi apply`, split into macOS-only scripts. Run `chezmoi apply` explicitly to configure macOS preferences and Terminal. Background `chezmoi update` skips both GUI scripts while retaining the other setup and maintenance scripts. Each uses `onchange` so unchanged successful setup does not repeat. Changing the script or its hashed helper inputs reruns that setup; manually changing a system preference does not trigger it.

- **Preferences:** `run_onchange_after_30-gui-darwin-preferences.fish.tmpl` configures Finder, Dock, automatic updates, and mouse behavior. It closes System Settings when a graphical session is available before writing preferences. Some settings take effect after the application restarts or the user logs in again.
- **SSH:** `run_onchange_after_30-darwin-ssh.fish.tmpl` enables Remote Login with `sudo systemsetup -setremotelogin on`, then verifies that Remote Login reports `On`. Existing access restrictions remain in place. The terminal running chezmoi needs Full Disk Access to change Remote Login. Command failures or a disabled result fail setup so the next apply retries. See [Apple's systemsetup reference](https://support.apple.com/guide/remote-desktop/apd95406b8d/mac).
- **Touch ID:** `run_onchange_after_20-darwin-touch-id.fish.tmpl` enables sudo Touch ID through `/etc/pam.d/sudo_local`. An existing sufficient `pam_tid.so` rule needs no change. If other active `auth` rules exist without that rule, setup fails without changing the file: enable Touch ID manually in the intended authentication order, then run apply again. This prevents a new sufficient rule from bypassing existing required or requisite authentication checks. Otherwise, it prepends the rule while preserving the existing file; on first setup it uses Apple's `sudo_local.template`. It installs the result atomically as `root:wheel` with mode `0644`. Missing or unreadable input and failed installation stop setup. It does not keep sudo credentials alive in a background process.
- **Terminal:** `run_onchange_after_30-gui-darwin-terminal.fish.tmpl` imports the `My` theme and selects it as the default for new windows, updating existing tabs as before. The theme and AppleScript helpers stay in the repository's `macos/` directory and are read directly through chezmoi's source directory; their hashes trigger reconfiguration when they change. Import requires a graphical login and Automation permission. Terminal may open a new window during import. The script leaves new windows open to avoid closing unrelated sessions. Without a graphical session, the script exits without recording success. Run `chezmoi apply` again after logging in.

## Android Fish completions

`run_onchange_after_95-android-completions.fish.tmpl` runs on macOS and Linux during `chezmoi apply` when its rendered content changes. It includes hashes of the installed Android CLI version and the generator source. Priority `95` places generation after the `90`-series package updates and Python maintenance. If Android CLI is absent, it skips generation.

The [`android` Fish wrapper](./commands/toolchains#android) installs the CLI on first use. Completion generation checks for an installed executable and does not trigger the wrapper's installer. After first use, apply the completion script to generate completions. To apply only the wrapper and completion script from a specific checkout, replace `/path/to/chezmoi` below with its absolute path:

```shell
chezmoi --source /path/to/chezmoi apply --source-path /path/to/chezmoi/home/dot_config/fish/exact_functions/android.fish.tmpl /path/to/chezmoi/home/run_onchange_after_95-android-completions.fish.tmpl
```

The generator is `scripts/android-fish-completions.py`. The update script locates it through `CHEZMOI_SOURCE_DIR` and runs it with uv-managed Python 3.13, independently of the caller's Python project and with interpreter downloads disabled. It reads the full CLI help tree, joins wrapped descriptions, syntax-checks the generated Fish definitions, and atomically installs `~/.config/fish/completions/android.fish`. Failures preserve the previous file. The generated file stays local through `.chezmoiignore.tmpl`; each machine uses its installed CLI. Opening a terminal and completing commands never runs Python or invokes Android CLI, including version queries.

Install or upgrade Android CLI, then run `chezmoi apply`. Changes made outside chezmoi are detected only at apply time. Templates render before scripts execute: if the same apply upgrades Android CLI after template evaluation, run apply again to detect the new version. Only chezmoi decides whether regeneration is needed; invoking the generator directly always rebuilds the file.

To rebuild a deleted or manually changed output without changing the CLI version, run:

```shell
uv run --quiet --no-project --managed-python --no-python-downloads --python 3.13 --script "$(chezmoi source-path)/../scripts/android-fish-completions.py"
```

After generating, new Fish shells load the result automatically. Reload it in an existing shell with `source ~/.config/fish/completions/android.fish`.

## Elan Fish completions

`run_onchange_after_95-elan-completions.fish.tmpl` runs on macOS and Linux. Its rendered content includes a hash of `command elan --version` from Fish's PATH, so `chezmoi apply` regenerates completions when the installed version changes. If elan is absent, generation is skipped without invoking the installer wrapper.

The script runs `elan completions fish`, checks that the output is nonempty and valid Fish syntax, then atomically replaces `~/.config/fish/completions/elan.fish`. Failures preserve the previous file. Generated completions remain local through `.chezmoiignore.tmpl`.

After first using the [`elan` wrapper](./commands/toolchains#elan), or after upgrading elan, run `chezmoi apply`. Templates render before scripts execute; if an upgrade happens during the same apply, run apply again to detect the new version. New Fish sessions load the generated file automatically. Existing sessions can load it with `source ~/.config/fish/completions/elan.fish`.

## Managed directories

Fish startup snippets and functions, Ghostty configuration, and Orchard packages use `exact_` source directories. Chezmoi removes unmanaged entries in those directories during file application, and includes those removals in `diff` and dry-run output. Nested directories that need the same policy also carry `exact_`; the policy is not recursive by itself. Keep installer-owned files such as Fish's `conf.d/apm.fish` in `.chezmoiignore.tmpl`. Other configuration directories retain their existing ownership.

## Validation

Check names, references, and dependency order. Render supported and unsupported platforms; check Fish syntax and formatting for nonempty output. Preview with `chezmoi apply --dry-run --verbose --source-path <source-file>`. A preview does not execute commands; verify changed runtime behavior separately, including retry and failure paths.
