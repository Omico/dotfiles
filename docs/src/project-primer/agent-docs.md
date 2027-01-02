# Agent Docs

## Source files

- Keep root `AGENTS.md` limited to the [Project Primer](../project-primer.md) link and reading requirement.
- Treat `home/dot_agents/AGENTS.md` as generated English instructions. Change the behavior specification at its authoritative source and follow its generation and delivery instructions.
- If the source is unclear, confirm it before updating the file. Review the generated instructions for changes in scope, permissions, and exceptions.
- Preserve local edits and the client link in `home/dot_codex/symlink_AGENTS.md`. Verify the managed file against the approved output. Deploy only with authorization.
- Edit the primer and [Commands docs](commands-docs.md) by hand. Follow [Markdown](markdown.md).
- Edit [Agent Skills](../agent-skills/) in `.agents/skills/`. The build generates `docs/src/agent-skills/`, `sidebar.generated.mts`, and `nav.generated.mts`. Never edit generated files.
- Use the `vitepress` skill with the repository docs scripts.

## Verification

After changing `.agents/`, `docs/`, or `.github/workflows/docs.yml` (Deploy docs), run `pnpm --filter ./docs docs:build` from the repository root.
