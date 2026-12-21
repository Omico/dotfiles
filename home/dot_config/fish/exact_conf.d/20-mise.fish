#!/usr/bin/env fish

command -q mise; and mise activate fish | source
or test $status -eq 127
