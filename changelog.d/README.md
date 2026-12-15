# Changelog Fragments

Add one Towncrier fragment for each convention change that consumers should
notice. Editorial changes, typo fixes, pure rewording, and repo tooling changes
do not need fragments.

Name fragments `<pr-number>.<type>.md`. Use `<pr-number>.<type>.<counter>.md`
for multiple fragments of the same type.

Without a pull request number, use `+<description>.<type>.md`, for example
`+span-name-templates.clarification.md`.

Supported types:

- `breaking` - breaking changes, including replacing a previously specified
  recorded value for the same recording condition
- `deprecation` - deprecations
- `component` - new components
- `enhancement` - enhancements
- `bugfix` - bug fixes
- `clarification` - clarifications

Preview the next changelog section with:

```bash
VERSION=$(make -s print-version)
PYTHONUTF8=1 uv run --project changelog.d --locked towncrier build --config changelog.d/towncrier.toml --draft --version "$VERSION"
```
