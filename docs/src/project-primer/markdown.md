# Markdown

## Structure

- Keep human-facing docs under `docs/`. Follow [English only](english-only.md).
- Use stable, descriptive headings. Reference sections by name and omit section numbers.
- Prefer unordered lists with bold labels for prose.
- Keep each paragraph or list item on one source line unless syntax requires a break. Shorten or split long prose to meet line limits.
- Apply the same structure to long comments and generated Markdown.

## Verification

From the repository root, run `node docs/scripts/markdownlint.mjs`. Add `--fix` for automatic fixes. Resolve all issues.
