# Agent Docs

## Source files

- Keep root `AGENTS.md` limited to the [Project Primer](../project-primer.md) link and reading requirement.
- Cross-project defaults live in `home/dot_agents/AGENTS.md`. Codex uses `home/dot_codex/symlink_AGENTS.md`.
- Edit the primer and [Commands docs](commands-docs.md) by hand. Follow [Markdown](markdown.md).
- Edit [Agent Skills](../agent-skills/) in `.agents/skills/`. The build generates `docs/src/agent-skills/`, `sidebar.generated.mts`, and `nav.generated.mts`. Never edit generated files.
- Use the `vitepress` skill with the repository docs scripts.

## Verification

After changing `.agents/`, `docs/`, or `.github/workflows/docs.yml` (Deploy docs), run `pnpm --filter ./docs docs:build` from the repository root.
