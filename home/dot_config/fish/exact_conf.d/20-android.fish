#!/usr/bin/env fish

set -l android_sdk "$ANDROID_HOME"
if test -z "$android_sdk"; or not test -d "$android_sdk/platform-tools"
    switch "$fish_platform"
        case darwin
            set android_sdk "$HOME/Library/Android/sdk"
        case linux wsl
            set android_sdk "$HOME/Android/Sdk"
    end

    if test -z "$android_sdk"; or not test -d "$android_sdk/platform-tools"
        command -q android; or return 0
        set android_sdk (command android info sdk 2>/dev/null); or return 0
        test -n "$android_sdk"; or return 0
        test -d "$android_sdk/platform-tools"; or return 0
    end
end

set -gx ANDROID_HOME "$android_sdk"
set -l platform_tools "$ANDROID_HOME/platform-tools"
contains -- "$platform_tools" $PATH; or fish_add_path --path "$platform_tools"
