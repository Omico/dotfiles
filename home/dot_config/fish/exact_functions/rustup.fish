#!/usr/bin/env fish

function rustup --description 'Ensure rustup is installed, then run rustup with given arguments'
    __ensure_binary_and_forward \
        --bin "$HOME/.cargo/bin/rustup" \
        --name rustup \
        --install __rustup_install \
        -- $argv
end

function __rustup_install --description 'internal: install rustup'
    __run_installer https://sh.rustup.rs sh -s -- -y
end
