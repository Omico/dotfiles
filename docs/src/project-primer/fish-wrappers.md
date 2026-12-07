# Fish Installer Wrappers

Read this when adding a wrapper that installs an upstream CLI when its binary is missing.

Reuse `__ensure_binary_and_forward` from `home/dot_config/fish/exact_conf.d/00-core-functions.fish`. Keep public wrappers thin and do not duplicate that helper under `exact_functions/`.

```fish
__ensure_binary_and_forward --bin <path> --name <short_name> --install <function> -- $argv
```

- Pass `--install` with a function that installs the binary; the function receives the binary path.
- Put first-time session setup in that function when the current shell must be activated after install.
- Put `--` before `$argv` so user flags are forwarded to the installed command.
- Follow `home/dot_config/fish/exact_functions/rustup.fish` and `home/dot_config/fish/exact_functions/bun.fish` as examples, and `home/dot_config/fish/exact_functions/mise.fish` when install also activates the current session.
