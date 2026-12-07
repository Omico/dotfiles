#!/usr/bin/env fish

function fish-startup --description 'Profile Fish startup and print the slowest commands'
    set -l usage "Usage: fish-startup [-i|--interactive]"

    argparse --name fish-startup i/interactive h/help -- $argv
    or begin
        echo $usage >&2
        return 1
    end

    if set -q _flag_help
        echo $usage
        return 0
    end

    if test (count $argv) -gt 0
        echo $usage >&2
        return 1
    end

    set -l startup_flag -c
    set -l mode_label non-interactive
    if set -q _flag_interactive
        set startup_flag -ic
        set mode_label interactive
    end

    set -l profile (command mktemp /tmp/fish-start.XXXXXX)
    or return 1
    set -l profile_error (command mktemp /tmp/fish-start-err.XXXXXX)
    or begin
        command rm -f $profile
        return 1
    end

    command fish --profile-startup $profile $startup_flag exit >/dev/null 2>$profile_error
    set -l profile_status $status
    if test $profile_status -ne 0
        printf "fish-startup: fish exited with status %s\n" $profile_status >&2
        command rm -f $profile_error
        return $profile_status
    end

    if string match -q -r fnm_multishells <$profile_error
        and string match -q -r 'Operation not permitted' <$profile_error
        echo "fish-startup: sandbox denied fnm_multishells; this sample is invalid" >&2
        command rm -f $profile $profile_error
        return 1
    end
    command rm -f $profile_error

    printf "mode: %s (%s)\n" $mode_label $startup_flag
    echo "wall:"
    set -l sample 1
    while test $sample -le 5
        command /usr/bin/time -p fish $startup_flag exit 2>&1 >/dev/null
        or begin
            printf "fish-startup: timing sample %s failed\n" $sample >&2
            return 1
        end
        set sample (math $sample + 1)
    end

    printf "profile: %s\n" $profile
    command sort -nrk2 $profile | command head -n 30
end
