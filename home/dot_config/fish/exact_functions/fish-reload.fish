#!/usr/bin/env fish

function fish-reload --description "Reload the fish configuration"
    set -l _verbose 0

    if test (count $argv) -gt 0
        switch $argv[1]
            case -v --verbose
                set _verbose 1
            case '*'
                echo "Usage: fish-reload [-v|--verbose]" >&2
                return 1
        end
    end

    if test $_verbose -eq 1
        echo "🔄 Reloading fish configuration..."
    end

    set -l files
    set -l fish_bin (status fish-path)
    if test -f "$__fish_config_dir/config.fish"
        set -a files "$__fish_config_dir/config.fish"
    end
    set -a files "$__fish_config_dir"/conf.d/*.fish

    for file in $files
        $fish_bin --no-config --no-execute "$file"; or return $status
    end
    for file in $files
        source "$file"; or return $status
        if test $_verbose -eq 1
            echo "✅ Reloaded "(string replace "$HOME" "~" "$file")
        end
    end

    echo "✨ Configuration reloaded!"
end
