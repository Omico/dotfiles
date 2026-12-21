#!/usr/bin/env fish

command -q fnm; and fnm env --use-on-cd --shell fish | source
or test $status -eq 127
