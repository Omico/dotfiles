#!/usr/bin/env fish

function setup-cloudflare-warp --description "Install and configure Cloudflare WARP"
    brew install --cask cloudflare-warp; or return $status
    warp-cli registration new; or return $status
    warp-cli connect; or return $status
    warp-cli mode warp+doh; or return $status
    warp-cli tunnel host add "*.tailscale.com"; or return $status

    set -l derp_map "$(curl -fsS https://controlplane.tailscale.com/derpmap/default)"; or return $status
    set -l addresses (printf '%s\n' "$derp_map" | jq -er '.Regions[].Nodes[] | .IPv4, .IPv6 | strings | select(length > 0)'); or return $status
    for address in $addresses
        warp-cli tunnel ip add "$address" >/dev/null; or return $status
    end
end
