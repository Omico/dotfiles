#!/usr/bin/env fish

function pi --description 'Install Pi on first use and forward arguments'
    __ensure_binary_and_forward \
        --bin "$HOME/.local/bin/pi" \
        --name Pi \
        --install __pi_install \
        -- $argv
end

function __pi_install --description 'internal: install Pi'
    __run_installer https://pi.dev/install.sh sh
end
