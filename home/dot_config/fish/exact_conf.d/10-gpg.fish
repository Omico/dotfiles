#!/usr/bin/env fish

if isatty stdin
    set -gx GPG_TTY (tty)
end
