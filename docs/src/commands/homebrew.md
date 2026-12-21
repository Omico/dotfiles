# Homebrew

**Platforms:** macOS (`darwin`)

Manage the chezmoi-tracked `Brewfile` and keep installed packages up to date.

## `brew-backup`

Dump taps, formulae, casks, and Mac App Store apps to the repo `Brewfile`, then commit only that file when it changes. Other staged files stay staged.

Stop if export, diff inspection, staging, or commit fails, and return the failed step's status. Compare the export with `HEAD` so a retry includes changes staged by a failed commit. An export matching `HEAD` succeeds without creating a commit.

Inspect changes directly with Git so its normal diff status does not produce a chezmoi error message.

## `brew-restore`

Install packages from the chezmoi `Brewfile`.

## `brew-update`

Run `brew update`, `brew upgrade`, `brew cleanup`, and `brew autoremove`, plus `mas upgrade` when `mas` is available.

Stop at the first failed step and return its error status. The automatic Homebrew update during `chezmoi update` also reports this failure.

## `brew-bump-omico`

Run `brew bump --tap omico/tap --no-fork --open-pr`.
