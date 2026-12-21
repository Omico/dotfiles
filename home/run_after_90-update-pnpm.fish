#!/usr/bin/env fish

command -q pnpm; or exit 0
# Ignore project version declarations during the global update.
pnpm --dir / self-update
