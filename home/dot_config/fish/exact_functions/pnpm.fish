#!/usr/bin/env fish

function pnpm --description 'Install pnpm on first use, then forward arguments'
    if test -z "$PNPM_HOME"; or not contains -- "$PNPM_HOME/bin" $PATH
        source "$__fish_config_dir/conf.d/99-pnpm.fish"; or return 1
    end
    __ensure_binary_and_forward \
        --bin "$PNPM_HOME/bin/pnpm" \
        --name pnpm \
        --install __pnpm_install \
        -- $argv
end

function __pnpm_install --description 'internal: install standalone pnpm'
    set -l installer (curl -fsSL https://get.pnpm.io/install.sh | string collect)
    test $pipestatus[1] -eq 0; or return 1
    env PNPM_NO_MODIFY_PATH=1 sh -c "$installer" >&2; or return $status
    test -x "$argv[1]"
end
