# Fish Installer Wrappers

For missing binaries, reuse `__ensure_binary_and_forward` from `home/dot_config/fish/exact_conf.d/00-core-functions.fish`. Keep public wrappers thin. Never copy the helper into `exact_functions/`.

```fish
__ensure_binary_and_forward --bin <path> --name <short_name> --install <function> -- $argv
```

The installer receives the binary path. Install there and activate the current session if needed. Keep `--` before `$argv` to forward flags.

See `rustup.fish`, `bun.fish`, and `mise.fish` (session activation) under `home/dot_config/fish/exact_functions/`.
