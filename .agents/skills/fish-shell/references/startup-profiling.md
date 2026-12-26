# Fish Startup Profiling

## Measure

Use the default mode for scripts (`-c`) and interactive mode for prompts (`-ic`).

```shell
fish-startup
fish-startup --interactive
```

The command saves `--profile-startup` output under `/tmp`, prints five `/usr/bin/time -p` samples, then ranks slow rows. Read costs below 10 ms from profile rows. Plain `--profile` starts after configuration.

Fish needs read access to `~/.config/fish` and write access to `~/.local/state`. Sandbox denials such as `fnm_multishells` failures invalidate samples. Expect nonzero status and no ranking.

## Read the profile

Rows show self time and inclusive time in microseconds, then the command. Sort slowest first with `sort -nrk2`. Fish help shows ascending `sort -nk2`.

More dashes before `>` mean deeper calls. Find the deepest high-self-time command. A `conf.d` loop totals the phase.

## Interpret

Commands observed in `-c` run outside interactive-only guards. Check recurring `conf.d` costs such as `brew shellenv`, `fnm env`, `mise activate`, `starship init`, and `android info sdk`.

Empty `mise ls` output or auto-update-only configuration indicates no tools from activation in the checked directories.

## Report

Give mode, repeated timings, and each expensive command's self time, inclusive time, and source file. Identify the slowest. Separate untracked local `config.fish` from repository files. List unchecked files and directories. Omit secrets and credential names.

Recommend changes only for measured commands. Specify behavior to preserve, including PATH entries, prompts, or custom SDK locations.
