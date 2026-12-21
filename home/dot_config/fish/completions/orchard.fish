#!/usr/bin/env fish

# Orchard completions for Fish shell

function __orchard_app_ids
    set -l config_home "$XDG_CONFIG_HOME"
    string match -q '/*' -- "$config_home"; or set config_home "$HOME/.config"
    set -l apps_dir "$config_home/orchard/apps"
    if test -d "$apps_dir"
        for f in $apps_dir/*.fish
            string replace -r '.*/([^/]+)\.fish$' '$1' -- $f
        end
    end
end

function __orchard_subcommands
    echo list
    echo validate
    echo install
    echo migrate
    echo cleanup
end

function __orchard_needs_subcommand
    not __fish_seen_subcommand_from (__orchard_subcommands)
end

# First arg subcommands:
# - list
# - validate
# - install
# - migrate
# - cleanup
complete -c orchard -c executable_orchard -f -n __orchard_needs_subcommand -a list -d 'List all app definitions and install status'
complete -c orchard -c executable_orchard -f -n __orchard_needs_subcommand -a validate -d 'Validate orchard app definitions'
complete -c orchard -c executable_orchard -f -n __orchard_needs_subcommand -a install -d 'Download and install the given app'
complete -c orchard -c executable_orchard -f -n __orchard_needs_subcommand -a migrate -d 'Migrate from other sources (e.g. Homebrew casks)'
complete -c orchard -c executable_orchard -f -n __orchard_needs_subcommand -a cleanup -d 'Remove orchard cache directory'

# After validate:
# - optional arguments:
#   - <app_id>...
complete -c orchard -c executable_orchard -n '__fish_seen_subcommand_from validate' -xa '(__orchard_app_ids)'

# After install:
# - argument:
#   - <app_id>
# - options:
#   - --force
complete -c orchard -c executable_orchard -n '__fish_seen_subcommand_from install' -l force -d 'Reinstall even if already installed'
complete -c orchard -c executable_orchard -n '__fish_seen_subcommand_from install' -xa '(__orchard_app_ids)'

# After migrate:
# - argument:
#   - <source> (currently brew)
# - options:
#   - --plan
complete -c orchard -c executable_orchard -n '__fish_seen_subcommand_from migrate' -a brew -d 'Migrate outdated Homebrew casks to orchard'
complete -c orchard -c executable_orchard -n '__fish_seen_subcommand_from migrate' -l plan -d 'Show what would be migrated without changes'
