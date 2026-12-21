#!/usr/bin/env fish

set -l android_sdk
for candidate in "$HOME/Library/Android/sdk" "$HOME/Android/Sdk"
    if test -d "$candidate/platform-tools"
        set android_sdk $candidate
        break
    end
end

if test -z "$android_sdk"; and command -q android
    set android_sdk (command android info sdk 2>/dev/null)
    if test $status -ne 0; or test -z "$android_sdk"; or not test -d "$android_sdk/platform-tools"
        set android_sdk
    end
end

if test -n "$android_sdk"; and not contains -- "$android_sdk/platform-tools" $PATH
    fish_add_path --path "$android_sdk/platform-tools"
end
