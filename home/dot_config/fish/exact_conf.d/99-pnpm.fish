#!/usr/bin/env fish

if test -z "$PNPM_HOME"
    if test -n "$XDG_DATA_HOME"
        set -gx PNPM_HOME "$XDG_DATA_HOME/pnpm"
    else if test "$fish_platform" = darwin
        set -gx PNPM_HOME "$HOME/Library/pnpm"
    else
        set -gx PNPM_HOME "$HOME/.local/share/pnpm"
    end
end

if set -l index (contains -i -- "$PNPM_HOME/bin" $PATH)
    set -e PATH[$index]
end
set -gx --prepend PATH "$PNPM_HOME/bin"
