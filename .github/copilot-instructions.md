# Repository conventions

See [AGENTS.md](../AGENTS.md) for conventions that apply across the repository.
Files under [instructions/](instructions/) apply to matching paths.

## Code style

- Prefer simple syntax over dense or clever equivalents.
- Let exceptions propagate unless the code can handle them.
- Use explicit, descriptive names over compact ones.

## Pull requests

- Use the [`pr-description` skill](skills/pr-description/SKILL.md) when drafting
  or editing a PR description.
- Verify the author's claims against the diff, including claims in docstrings,
  comments, and READMEs. Existing approvals do not count as evidence.
- Lead the review with what the change fails to establish. Put naming, links,
  and changelog fragments last.
- Review the YAML model behind changes to generated registry pages and tables,
  not the generated Markdown.
