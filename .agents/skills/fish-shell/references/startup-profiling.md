# Fish Startup Profiling

Use this reference when measuring Fish startup time. Attribute the microseconds to commands.

## Measure

Write the profile under `/tmp`, outside the repository. The example uses `-c` for scripts and `fish -c`. For the interactive prompt, use `-ic`.

```bash
profile=$(mktemp /tmp/fish-start.XXXXXX)
fish --profile-startup "$profile" -c exit
sort -nrk2 "$profile"
```

Profile with `--profile-startup`. `fish --profile` starts after configuration loads and records only the trailing command.

Run the profiler where it can read `~/.config/fish` and write `~/.local/state`. A sandbox denial such as `Operation not permitted` on `fnm_multishells` invalidates that sample.

Take wall time from five `/usr/bin/time -p` runs of the same `fish -c exit` or `fish -ic exit`. `/usr/bin/time` hides costs below about 10 ms, so read those costs from the profile.

## Read the profile

Each row has self microseconds, inclusive microseconds, and the command. `sort -nrk2` orders inclusive time with the slowest row first. `fish --help` shows ascending `sort -nk2`.

More `-` marks before `>` mean a deeper call. Act on the deepest command with a large self time. A `for file in .../conf.d/*.fish` row is the total for that phase.

Map the command to the file Fish sourced. Each sourced file is its own owner. Treat `~/.config/fish/config.fish` as machine-local when the repository does not track it, and report that file separately from repository files.

Name the command and the file. Leave secret values and credential names out of the report.

## Interpret

In `conf.d`, `brew shellenv`, `fnm env`, `mise activate`, `starship init`, and `android info sdk` run for every shell that sources them.

A command in the `-c` profile has no `status is-interactive` guard.

An empty `mise ls`, or a config that only enables auto-update, means that activation provides no tool in the directories you checked. Name any directories you did not check.

## Report

- **Mode**: `-c` or `-ic`.
- **Wall time**: the repeated `/usr/bin/time` result.
- **Slowest command**: self time and source file.
- **Rows**: each expensive command with self time, inclusive time, and owner.
- **Unchecked**: machine-local files and project directories you did not check.

Recommend a change only for a command the profile measured. State the behavior that must remain, such as a `PATH` entry, an interactive prompt, or a non-default SDK location.
