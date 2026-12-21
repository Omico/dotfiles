#!/usr/bin/env fish

function fish_add_path_if_exists
    for dir in $argv
        if test -d "$dir"
            fish_add_path "$dir"
        end
    end
    return 0
end

function __fish_load_config_dir
    set -l dir $argv[1]
    test -z "$dir"; and return
    if test -d "$dir"
        for f in "$dir"/*.fish
            test -r "$f"; and source "$f"
        end
    end
end

function __run_installer -a url
    set -l installer "$(curl --proto '=https' --tlsv1.3 -fsSL "$url")"; or return $status
    printf '%s\n' "$installer" | $argv[2..]
end

function __ensure_binary_and_forward --description 'internal: run installer if binary missing, then forward argv'
    argparse bin= name= install= -- $argv
    or return

    set -q _flag_bin; and set -q _flag_name; and set -q _flag_install
    or begin
        printf "%s: --bin, --name, and --install are required.\n" (status function) >&2
        return 1
    end

    set -l bin $_flag_bin

    if not test -x "$bin"
        printf "%s not found; installing...\n" $_flag_name >&2
        $_flag_install $bin
        or begin
            printf "%s installation failed.\n" $_flag_name >&2
            return 1
        end
    end

    command $bin $argv
end
